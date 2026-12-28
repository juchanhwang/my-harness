# Message Queues

## 목차

1. [Event-Driven Architecture 기본](#event-driven-architecture-기본)
2. [BullMQ Job Queue](#bullmq-job-queue)
3. [Redis Streams & Pub/Sub](#redis-streams--pubsub)
4. [Saga Pattern](#saga-pattern)
5. [Outbox Pattern (Transactional Outbox)](#outbox-pattern-transactional-outbox)
6. [Dead Letter Queue (DLQ)](#dead-letter-queue-dlq)
7. [실무 가이드라인](#실무-가이드라인)

## Event-Driven Architecture 기본

이벤트 기반 아키텍처는 서비스 간 결합도를 낮추고, 비동기 처리를 통해 확장성을 확보한다.

### 핵심 개념

* **Event**: 시스템에서 발생한 사실 (과거형: `OrderCreated`, `PaymentCompleted`)
* **Producer**: 이벤트를 발행하는 주체
* **Consumer**: 이벤트를 구독하고 처리하는 주체
* **Broker**: 이벤트를 중개하는 시스템 (Redis, RabbitMQ, Kafka)

```typescript
// 이벤트 타입 정의
interface DomainEvent<T = unknown> {
  id: string;
  type: string;
  data: T;
  timestamp: Date;
  metadata: {
    correlationId: string;
    causationId?: string;
    userId?: string;
  };
}

interface OrderCreatedEvent extends DomainEvent<{
  orderId: string;
  userId: string;
  items: Array<{ productId: string; quantity: number; price: number }>;
  totalAmount: number;
}> {
  type: 'order.created';
}
```

## BullMQ Job Queue

BullMQ는 Redis 기반 Node.js job queue로, 안정적인 비동기 작업 처리에 적합하다.

### 기본 패턴

```typescript
import { Queue, UnrecoverableError, Worker } from 'bullmq';
import { Redis } from 'ioredis'; // BullMQ 6은 ioredis를 함께 설치하지 않는다 — 직접 설치한다

const queueRedis = { host: 'localhost', port: 6379 }; // 캐시용 Redis와 다른 인스턴스 (아래 「운영 필수 설정」)

// Worker용 — 블로킹 명령을 쓰므로 maxRetriesPerRequest는 null이어야 한다
const connection = new Redis({ ...queueRedis, maxRetriesPerRequest: null });
// Queue(발행)용 — Redis가 죽었을 때 HTTP 요청이나 트랜잭션이 매달리지 않고 바로 실패한다
const producerConnection = new Redis({
  ...queueRedis,
  maxRetriesPerRequest: 1,
  enableOfflineQueue: false,
  commandTimeout: 5_000,
});

// Queue 생성 — 앱 시작 때 한 번만 만든다
function createQueue(name: string): Queue {
  const queue = new Queue(name, { connection: producerConnection });
  queue.on('error', (err) => console.error(`Queue ${name} error:`, err.message));
  return queue;
}

const emailQueue = createQueue('email');

// Job 추가
await emailQueue.add(
  'welcome-email',  // job name
  {                  // job data
    to: 'user@example.com',
    template: 'welcome',
    variables: { name: 'Abel' },
  },
  {                  // job options
    delay: 5000,              // 5초 후 실행
    attempts: 3,              // 최대 3회 시도
    backoff: {
      type: 'exponential',
      delay: 2000,            // 재시도 전 대기 2s, 4s (3회 시도면 대기는 두 번)
    },
    removeOnComplete: { age: 3600 },   // 완료 후 1시간 보관
    removeOnFail: { age: 86400 * 7 },  // 실패 시 7일 보관
  }
);

// Worker 생성
const emailWorker = new Worker(
  'email',
  async (job) => {
    console.log(`Processing ${job.name} [${job.id}]`); // job.data에는 이메일·토큰이 있을 수 있어 남기지 않는다

    switch (job.name) {
      case 'welcome-email':
        await sendEmail(job.data);
        break;
      case 'password-reset':
        await sendPasswordResetEmail(job.data);
        break;
      default: // 그냥 끝내면 처리하지 않은 job이 completed가 된다
        throw new UnrecoverableError(`Unknown job: ${job.name}`);
    }
  },
  {
    connection,
    concurrency: 5,        // 동시 처리 수
    limiter: {
      max: 100,            // 최대 100개
      duration: 60000,     // 1분당
    },
  }
);

// 이벤트 핸들링
emailWorker.on('completed', (job) => {
  console.log(`Job ${job.id} completed`);
});

emailWorker.on('failed', (job, err) => {
  console.error(`Job ${job?.id} failed:`, err.message);
});

// Redis 연결 장애는 이 이벤트로만 드러난다 — Worker마다 반드시 붙인다
emailWorker.on('error', (err) => {
  console.error('Worker error:', err.message);
});

// lock을 갱신하지 못한 job은 다른 Worker가 다시 실행한다
emailWorker.on('stalled', (jobId) => {
  console.warn(`Job ${jobId} stalled`);
});
```

### 운영 필수 설정

```
# BullMQ 전용 Redis의 redis.conf
maxmemory-policy noeviction
appendonly yes
appendfsync everysec
```

* **캐시와 다른 인스턴스**: eviction 정책은 인스턴스 단위다. `noeviction`이 아니면 메모리가 찼을 때 job 키가 오류 없이 지워진다.
* **AOF**: 재시작해도 대기 job이 남는다. 마지막 1초는 잃을 수 있으므로 잃으면 안 되는 이벤트는 outbox에 둔다.
* **`error` 리스너**: Queue·Worker·FlowProducer마다 붙인다. 연결 장애가 이 이벤트로만 드러난다.
* **`removeOnComplete`·`removeOnFail`**: 기본값이 영구 보관이라 정하지 않으면 메모리가 계속 찬다.
* **stalled job**: Worker가 죽거나 event loop가 막혀 lock(기본 30초)을 갱신하지 못하면 job이 다시 실행된다. 처리기는 멱등하게 짜고, CPU를 오래 쓰는 작업은 sandboxed processor로 옮긴다. 종료할 때는 `await worker.close()`를 부른다([resilience.md](resilience.md)).
* **`jobId`**: `:`와 정수 문자열(`'123'`)은 예외가 난다. 같은 ID의 job이 남아 있으면 완료된 job이라도 새 job은 **교체되지 않고 무시된다**.
* **job data**: 비밀값과 개인정보 대신 ID를 넣고 Worker에서 조회한다. Redis와 DLQ에 그대로 남는다.

> 근거: [BullMQ — Going to production](https://docs.bullmq.io/guide/going-to-production)

### 반복 작업 (Cron)

같은 scheduler ID로는 하나만 유지된다. 단 시작할 때마다 `upsertJobScheduler`를 그대로 부르면, 실행 시각에 Worker가 꺼져 있어 **밀린 실행이 지워지고** 다음 주기로 넘어간다(3시 작업인데 3시에 배포하면 그날 작업이 빠진다). 일정이 바뀌었을 때만 부른다. `queue.add()`의 `repeat` 옵션은 BullMQ 6에서 제거됐다. 타입 검사를 우회해 넘기면 오류 없이 **한 번만** 실행된다.

```typescript
// 앱 시작 때 부른다. 등록된 일정이 같으면 건드리지 않아 밀린 실행이 남는다
async function ensureDailyJob(queue: Queue, id: string, pattern: string, tz: string): Promise<void> {
  const current = await queue.getJobScheduler(id);
  if (current?.pattern === pattern && current.tz === tz) return;
  await queue.upsertJobScheduler(id, { pattern, tz }, { name: id, data: {} });
}

// 매일 자정에 실행
await ensureDailyJob(reportQueue, 'daily-report', '0 0 * * *', 'Asia/Seoul');

// 5분마다 실행 — 한 번 빠져도 곧 다시 도는 짧은 주기는 그대로 불러도 된다
await healthQueue.upsertJobScheduler(
  'health-check',
  { every: 300_000 },
  { name: 'health-check', data: {} },
);
```

### Flow (의존 관계가 있는 Job)

```typescript
import { FlowProducer } from 'bullmq';

const flowProducer = new FlowProducer({ connection: producerConnection });
flowProducer.on('error', (err) => console.error('Flow connection error:', err.message));

// 자식이 최종 실패했을 때의 동작은 자식 쪽 opts로 정한다
const childOpts = { attempts: 3, failParentOnFailure: true };

await flowProducer.add({
  name: 'send-invoice',
  queueName: 'notification',
  data: { orderId: '123' },
  children: [
    {
      name: 'generate-pdf',
      queueName: 'document',
      data: { orderId: '123' },
      opts: childOpts,
    },
    {
      name: 'calculate-tax',
      queueName: 'billing',
      data: { orderId: '123' },
      opts: childOpts,
    },
  ],
});
// children이 모두 완료된 후 parent job 실행
```

옵션을 주지 않으면 자식이 최종 실패해도 부모는 `waiting-children`에 계속 머문다. 실패를 무시하고 부모를 실행하려면 `ignoreDependencyOnFailure`(실패 내용은 `job.getIgnoredChildrenFailures()`), 나머지 자식을 기다리지 않고 바로 실행하려면 `continueParentOnFailure`를 쓴다.

## Redis Streams & Pub/Sub

### Pub/Sub (간단한 실시간 메시징)

```typescript
// Publisher
const pub = new Redis();
await pub.publish('notifications', JSON.stringify({
  type: 'order.created',
  data: { orderId: '123' },
}));

// Subscriber
const sub = new Redis();
sub.on('message', (channel, message) => {
  const event = JSON.parse(message);
  console.log(`[${channel}]`, event.type);
});
await sub.subscribe('notifications');
```

> **주의**: Pub/Sub은 메시지를 저장하지 않는다. 구독자가 없으면 메시지 유실. 신뢰성이 필요하면 Streams 사용.

### Redis Streams (내구성 있는 이벤트 스트림)

```typescript
import { hostname } from 'node:os';

const STREAM = 'stream:orders';
const GROUP = 'payment-service';
const CONSUMER = `${hostname()}-${process.pid}`; // 인스턴스마다 달라야 한다
const RETRY_IDLE_MS = 60_000; // 처리 시간보다 길게 — 짧으면 처리 중인 메시지를 빼앗는다

type StreamEntry = [id: string, fields: string[] | null];

// Producer
await redis.xadd(
  STREAM,
  'MAXLEN', '~', 1_000_000,  // 스트림이 끝없이 커지지 않게 제한
  '*',  // auto-generate ID
  'type', 'order.created',
  'data', JSON.stringify({ orderId: '123', amount: 50000 })
);

// Consumer (Consumer Group으로 읽기) — BLOCK이 연결을 점유하므로 전용 연결을 쓴다
const streamRedis = redis.duplicate();

async function ensureGroup(): Promise<void> {
  try {
    await streamRedis.xgroup('CREATE', STREAM, GROUP, '0', 'MKSTREAM');
  } catch (err) {
    // 재시작하면 그룹이 이미 있다
    if (!(err instanceof Error && err.message.startsWith('BUSYGROUP'))) throw err;
  }
}

async function handleEntry([id, fields]: StreamEntry): Promise<void> {
  try {
    if (fields) { // null이면 MAXLEN으로 이미 잘려 나간 메시지 — ACK만 한다
      const type = fields[fields.indexOf('type') + 1];
      const data = JSON.parse(fields[fields.indexOf('data') + 1]);
      await processEvent(type, data);
    }
    // 처리 완료 확인 (ACK)
    await streamRedis.xack(STREAM, GROUP, id);
  } catch (err) {
    // ACK하지 않은 메시지는 PEL(pending 목록)에 남지만 '>'로는 다시 오지 않는다 — XAUTOCLAIM으로 되찾는다
    console.error(`Failed to process message ${id}:`, err);
  }
}

async function consumeStream(signal: AbortSignal): Promise<void> {
  await ensureGroup();

  while (!signal.aborted) {
    // 실패했거나 죽은 consumer가 쥐고 있던 메시지를 되찾아 재시도한다
    const [, reclaimed] = (await streamRedis.xautoclaim(
      STREAM, GROUP, CONSUMER, RETRY_IDLE_MS, '0-0', 'COUNT', 10
    )) as [cursor: string, entries: StreamEntry[]];
    for (const entry of reclaimed) await handleEntry(entry);

    const results = await streamRedis.xreadgroup(
      'GROUP', GROUP, CONSUMER,
      'COUNT', 10,
      'BLOCK', 5000,  // 5초 대기
      'STREAMS', STREAM, '>'
    );

    for (const [, messages] of results ?? []) {
      for (const entry of messages) await handleEntry(entry);
    }
  }
}
```

> 재전달이 있으므로 `processEvent`는 멱등해야 한다. 계속 실패하는 메시지는 끝없이 되돌아오므로 `XPENDING`의 전달 횟수가 한도를 넘으면 별도 스트림에 옮기고 ACK한다. Redis 8.4부터는 `XREADGROUP … CLAIM <min-idle-ms>`로 되찾기와 읽기를 한 번에 할 수 있다. ([XREADGROUP](https://redis.io/docs/latest/commands/xreadgroup/))

## Saga Pattern

분산 트랜잭션을 여러 로컬 트랜잭션의 연쇄로 구현하는 패턴.

### Choreography (이벤트 기반)

각 서비스가 이벤트를 발행하고, 다른 서비스가 반응. 중앙 조정자 없음.

```
OrderService → OrderCreated
  → PaymentService (listens) → PaymentCompleted
    → InventoryService (listens) → InventoryReserved
      → NotificationService (listens) → EmailSent

실패 시 보상 이벤트:
PaymentService → PaymentFailed
  → OrderService (listens) → OrderCancelled
```

**장점**: 서비스 간 결합도 낮음
**단점**: 플로우 추적 어려움, 디버깅 복잡

### Orchestration (중앙 조정)

Saga Orchestrator가 전체 흐름을 제어. 진행 상태를 메모리에만 두면 프로세스가 죽었을 때 보상이 실행되지 않으므로 **단계마다 DB에 저장**하고, 다시 실행될 때 저장된 단계부터 잇는다.

```typescript
interface SagaStep {
  name: string;
  // key: 단계마다 고정된 멱등 키. 같은 단계가 다시 실행돼도 상대 서비스가 한 번만 처리한다
  execute(ctx: OrderContext, key: string): Promise<unknown>;
  // key로 원래 작업을 찾아 되돌린다. 적용되지 않았으면 아무것도 하지 않고 성공해야 한다
  compensate(key: string): Promise<void>;
}

class OrderSaga {
  private steps: SagaStep[] = [
    {
      name: 'reserve-inventory',
      execute: (ctx, key) => inventoryService.reserve(ctx.items, key),
      compensate: (key) => inventoryService.release(key),
    },
    {
      name: 'process-payment',
      execute: (ctx, key) => paymentService.charge(ctx.orderId, key),
      compensate: (key) => paymentService.refundByKey(key),
    },
    {
      name: 'create-shipment',
      execute: (ctx, key) => shipmentService.create(ctx.orderId, key),
      compensate: (key) => shipmentService.cancelByKey(key),
    },
  ];

  // BullMQ Worker가 호출한다. 도중에 죽거나 예외가 나면 job 재시도가 저장된 단계부터 이어간다
  // sagas 테이블: id, status(running·compensating·completed·compensated), step(int, 기본 0), context(JSONB)
  async run(sagaId: string): Promise<void> {
    const [saga] = await db.select().from(sagas).where(eq(sagas.id, sagaId));
    if (!saga) throw new UnrecoverableError(`Saga ${sagaId} not found`);
    let { status, step } = saga;

    const save = (values: Partial<typeof sagas.$inferInsert>) =>
      db.update(sagas).set(values).where(eq(sagas.id, sagaId));

    while (status === 'running' && step < this.steps.length) {
      const { name, execute } = this.steps[step];
      try {
        await execute(saga.context, `${sagaId}-${name}`);
      } catch (error) {
        console.error(`Saga step "${name}" failed:`, error);
        status = 'compensating';
        await save({ status });
        break;
      }
      await save({ step: ++step });
    }

    // 보상 (역순). 타임아웃된 단계는 상대 쪽에 적용됐을 수 있으므로 실패한 단계부터 보상한다.
    // 보상이 실패하면 예외가 그대로 나가 job이 재시도된다 → 재시도를 다 쓰면 DLQ·알림으로 사람이 개입한다
    while (status === 'compensating' && step >= 0) {
      const { name, compensate } = this.steps[step];
      await compensate(`${sagaId}-${name}`);
      await save({ step: --step });
    }

    if (status === 'running') await save({ status: 'completed' });
    if (status === 'compensating') await save({ status: 'compensated' });
  }
}

// saga 행은 주문과 같은 트랜잭션에서 만들고, 실행 요청은 아래 Outbox로 발행한다
```

**장점**: 플로우 명확, 디버깅 쉬움
**단점**: Orchestrator가 단일 장애점이 될 수 있음

## Outbox Pattern (Transactional Outbox)

DB 트랜잭션과 이벤트 발행의 원자성을 보장한다. "DB 쓰기는 성공했는데 이벤트 발행 실패" 문제를 해결.

```sql
-- Outbox 테이블
CREATE TABLE outbox_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  aggregate_type VARCHAR(100) NOT NULL,
  aggregate_id VARCHAR(100) NOT NULL,
  event_type VARCHAR(100) NOT NULL,
  payload JSONB NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  published_at TIMESTAMPTZ,
  retry_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_outbox_pending ON outbox_events(created_at)
  WHERE status = 'pending';

-- 소비자의 중복 처리 방지 기록
CREATE TABLE processed_events (
  consumer VARCHAR(100) NOT NULL,
  event_id UUID NOT NULL,
  processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (consumer, event_id)
);
```

아래 `outboxEvents`·`processedEvents`는 위 두 테이블을 그대로 옮긴 Drizzle 스키마다. `event_type`에는 `.$type<EventType>()`, `payload`에는 `jsonb('payload').$type<Record<string, unknown>>()`를 붙인다.

```typescript
import { setTimeout as sleep } from 'node:timers/promises';

export type EventType = 'order.created' | 'order.submitted' | 'order.cancelled';

// 1. 비즈니스 로직 + outbox 테이블에 이벤트 저장 (같은 트랜잭션)
async function createOrder(userId: number, items: OrderItemInput[]) {
  return db.transaction(async (tx) => {
    // 금액은 클라이언트가 보낸 값이 아니라 DB의 상품 가격으로 계산한다
    const totalAmount = await calculateTotal(tx, items);

    const [order] = await tx.insert(orders).values({
      userId,
      status: 'draft',
      totalAmount,
    }).returning();

    // outbox 테이블에 이벤트 저장
    await tx.insert(outboxEvents).values({
      aggregateType: 'Order',
      aggregateId: String(order.id),
      eventType: 'order.created',
      payload: { orderId: order.id, userId, totalAmount }, // 객체 그대로 — JSON.stringify하지 않는다
    });

    return order;
  });
}

// 2. 이벤트 → 구독자 큐. job 하나는 Worker 하나만 가져가므로 구독자마다 큐를 따로 둔다.
//    구독자가 없는 이벤트도 빈 배열로 적는다 (빠뜨리면 컴파일 오류)
const subscriptions: Record<EventType, Queue[]> = {
  'order.created': [createQueue('order-inventory')],
  'order.submitted': [createQueue('order-payment'), createQueue('order-notification')],
  'order.cancelled': [],
};

const RELAY_BATCH = 100;

// 3. Outbox Relay — pending 이벤트를 발행하고, 발행한 개수를 돌려준다
async function relayOutboxEvents(): Promise<number> {
  return db.transaction(async (tx) => {
    // SKIP LOCKED: relay가 여러 개 떠 있어도 같은 행을 두 번 집지 않는다
    const events = await tx
      .select()
      .from(outboxEvents)
      .where(eq(outboxEvents.status, 'pending'))
      .orderBy(asc(outboxEvents.retryCount), asc(outboxEvents.createdAt)) // 실패한 이벤트는 뒤로 보낸다
      .limit(RELAY_BATCH)
      .for('update', { skipLocked: true });

    let published = 0;
    for (const event of events) {
      try {
        for (const queue of subscriptions[event.eventType]) {
          // jobId = 이벤트 ID: 커밋 전에 죽어 다시 발행해도, job이 남아 있는 동안은 중복 등록되지 않는다
          await queue.add(event.eventType, event.payload, {
            jobId: event.id,
            attempts: 5,
            backoff: { type: 'exponential', delay: 1000 },
            removeOnComplete: { age: 86_400 },
            removeOnFail: { age: 86_400 * 7 },
          });
        }
        await tx.update(outboxEvents)
          .set({ status: 'published', publishedAt: new Date() })
          .where(eq(outboxEvents.id, event.id));
        published++;
      } catch (err) {
        // 대부분 Redis 장애라서 포기하지 않고 pending으로 둔다. retry_count는 알림 기준으로만 쓴다
        console.error(`Failed to relay event ${event.id}:`, err);
        await tx.update(outboxEvents)
          .set({ retryCount: sql`${outboxEvents.retryCount} + 1` })
          .where(eq(outboxEvents.id, event.id));
        break; // 나머지도 실패할 가능성이 크다. 계속하면 타임아웃이 쌓이는 동안 트랜잭션이 열려 있다
      }
    }
    return published;
  });
}

// 4. 반복 실행 — setInterval은 앞 실행이 끝나기 전에 겹치므로 쓰지 않는다. 종료할 때 signal을 abort한다
async function runOutboxRelay(signal: AbortSignal): Promise<void> {
  while (!signal.aborted) {
    const published = await relayOutboxEvents().catch((err: unknown) => {
      console.error('Outbox relay failed:', err);
      return 0;
    });
    if (published < RELAY_BATCH) {
      await sleep(1000, undefined, { signal }).catch(() => {}); // abort되면 바로 깨어난다
    }
  }
}

// 5. 소비자 — 같은 이벤트가 두 번 올 수 있다. 처리 기록과 결과를 한 트랜잭션에 남겨 한 번만 반영한다
const inventoryWorker = new Worker('order-inventory', async (job) => {
  await db.transaction(async (tx) => {
    const [first] = await tx.insert(processedEvents)
      .values({ consumer: 'order-inventory', eventId: job.id! })
      .onConflictDoNothing()
      .returning();
    if (!first) return; // 이미 처리한 이벤트

    await reserveStock(tx, job.data.orderId);
  });
}, { connection });
inventoryWorker.on('error', (err) => console.error('Worker error:', err.message));
```

* **보장하는 것은 at-least-once다.** 외부 API를 부르는 소비자는 `processed_events`로 막을 수 없다(호출과 커밋이 원자적이지 않다). 이벤트에서 나온 고정 값을 상대 API의 멱등 키로 넘긴다.
* **순서는 보장하지 않는다.** relay가 여럿이거나 재시도가 끼면 뒤바뀐다. 소비자는 현재 상태를 조회해 판단한다.
* **정리**: `published` 행과 `processed_events`는 재발행될 수 있는 기간이 지난 뒤(예: 7일) 주기적으로 지운다. 오래된 `pending` 행의 개수와 나이를 알림으로 건다.

## Dead Letter Queue (DLQ)

최대 재시도 후에도 실패한 메시지를 별도 큐로 이동하여 수동 검토/재처리할 수 있게 한다.

```typescript
// BullMQ에서 DLQ 패턴 — Queue를 실패할 때마다 만들지 않는다
const ordersQueue = createQueue('orders');
const ordersDlq = createQueue('orders-dlq');

const retryOpts = {
  attempts: 5,
  backoff: { type: 'capped' }, // 내장 타입(fixed·exponential)이 아니어야 아래 backoffStrategy가 호출된다
  removeOnComplete: { age: 86_400 },
  removeOnFail: { age: 86_400 * 14 }, // DLQ 등록에 실패해도 원본 job에서 찾을 수 있게 남긴다
};

await ordersQueue.add('process-order', { orderId: '123' }, retryOpts);

const mainWorker = new Worker('orders', async (job) => {
  // 비즈니스 로직
  await processOrder(job.data);
}, {
  connection,
  settings: {
    backoffStrategy: (attemptsMade) => {
      return Math.min(1000 * 2 ** attemptsMade, 30000); // max 30s
    },
  },
});
mainWorker.on('error', (err) => console.error('Worker error:', err.message));

mainWorker.on('failed', async (job, err) => {
  // finishedOn이 없으면 재시도가 남아 있다. 횟수를 비교하면 재시도 없이 바로 실패하는
  // UnrecoverableError와 stalled 한도 초과를 놓친다
  if (!job?.finishedOn) return;

  try {
    // 최종 실패 → DLQ에 등록
    await ordersDlq.add('dead-letter', {
      originalName: job.name,
      originalData: job.data,
      error: err.message,
      failedAt: new Date(job.finishedOn).toISOString(),
      attempts: job.attemptsMade,
    }, { jobId: `orders-${job.id}-${job.finishedOn}` });
    await notifyOps({ type: 'dlq-entry', queue: 'orders', jobId: job.id });
  } catch (dlqErr) {
    console.error(`Failed to move job ${job.id} to DLQ:`, dlqErr);
  }
});

```

DLQ에는 **Worker를 붙이지 않는다**. Worker가 가져가면 completed가 되어 재처리할 대상이 사라진다. 쌓인 개수는 `ordersDlq.getWaitingCount()`로 감시하고, 원인을 고친 뒤 `originalData`를 원래 큐에 다시 넣는다(`jobId`를 `retry-<DLQ job ID>`로 고정하면 두 번 눌러도 한 번만 등록된다).

## 실무 가이드라인

| 요구사항                 | 추천 솔루션                                       |
| -------------------- | -------------------------------------------- |
| 간단한 비동기 작업 (이메일, 알림) | BullMQ                                       |
| 이벤트 스트리밍 (로그, 실시간)   | Redis Streams                                |
| 간단한 실시간 메시징 (채팅)     | Redis Pub/Sub                                |
| 대규모 이벤트 스트리밍         | Kafka (BullMQ로 시작 → 스케일 필요 시 전환)             |
| 분산 트랜잭션              | Saga (간단하면 Choreography, 복잡하면 Orchestration) |
| 이벤트 + DB 원자성         | Outbox pattern                               |

### 설계 원칙

1. **At-least-once delivery 가정**: 소비자는 반드시 멱등하게 구현
   > **멱등성 구현**: 소비자는 반드시 멱등해야 한다. Idempotency Key + 트랜잭션 기반 풀 구현은 [distributed-systems.md](distributed-systems.md#idempotency-설계) 참조.
2. **순서 보장이 필요하면**: 파티션/그룹 키 활용 (같은 orderId → 같은 파티션). Kafka는 파티션 키로 지원하고, BullMQ는 유료 Pro에만 그룹이 있다
3. **DLQ 항상 설정**: 재시도 실패 메시지는 반드시 DLQ로
4. **모니터링**: queue depth, processing time, failure rate, stalled 횟수, outbox `pending` 적체 모니터링 필수
5. **Backpressure**: consumer 처리 속도 < producer 속도 → rate limiting 적용

---

## Related

- [distributed-systems.md](distributed-systems.md) — Saga·Idempotency·Event-driven 아키텍처
- [resilience.md](resilience.md) — Worker graceful shutdown·재시도
- [concurrency.md](concurrency.md) — Consumer concurrency·backpressure
- [observability.md](observability.md) — BullMQ 메트릭·worker 로깅
