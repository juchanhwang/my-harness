# Distributed Systems

## 목차

1. [CAP Theorem](#cap-theorem)
2. [Consensus 패턴](#consensus-패턴)
3. [Idempotency 설계](#idempotency-설계)
4. [Distributed Locks](#distributed-locks)
5. [Leader Election 패턴](#leader-election-패턴)
6. [실무 가이드라인](#실무-가이드라인)

## CAP Theorem

분산 시스템에서 Consistency, Availability, Partition Tolerance 세 가지를 동시에 만족할 수 없다.

| 선택 | 특성           | 사용 사례                                          |
| -- | ------------ | ---------------------------------------------- |
| CP | 일관성 + 파티션 허용 | 주문 처리, 재고 관리 (PostgreSQL, MongoDB w/ majority) |
| AP | 가용성 + 파티션 허용 | SNS 피드, 좋아요 수 (Cassandra, DynamoDB)            |

### Eventual Consistency

강한 일관성(strong consistency)이 필요하지 않은 경우, 최종 일관성을 선택하여 성능과 가용성을 확보한다.

```typescript
// 예: 좋아요 수는 eventually consistent하게 처리
// 실시간 정확도보다 응답 속도가 중요
class LikeService {
  async addLike(postId: string, userId: string) {
    // 1. Redis에 즉시 반영 (빠른 응답). set이라 같은 사용자가 여러 번 눌러도 한 번만 들어간다
    await redis.sadd(`post:${postId}:likes`, userId);

    // 2. DB에 비동기 반영 (eventual consistency) — Worker는 PK (post_id, user_id) + ON CONFLICT DO NOTHING으로 저장
    await queue.add('sync-like', { postId, userId });
  }

  async getLikeCount(postId: string): Promise<number> {
    // Redis에서 읽기 (DB와 약간 차이 가능). 별도 카운터를 INCR하면 중복 좋아요까지 세므로 set의 크기를 읽는다
    return redis.scard(`post:${postId}:likes`);
  }
}
```

## Consensus 패턴

### Raft

분산 시스템에서 리더 선출과 로그 복제를 위한 합의 알고리즘.

* **Leader**: 클라이언트 요청을 받아 로그 엔트리를 생성, follower에 복제
* **Follower**: leader의 로그를 수신하고 복제
* **Candidate**: leader가 죽으면 follower가 candidate로 전환, 투표 시작

핵심 흐름:

1. Leader가 heartbeat를 보냄
2. Heartbeat timeout → follower가 candidate로 전환
3. 과반수 투표 확보 → 새 leader 선출
4. Leader가 로그 엔트리를 과반수에 복제 → commit

### Paxos

더 이론적이고 범용적인 합의 알고리즘. Proposer, Acceptor, Learner 역할. 실무에서는 Raft가 더 이해하기 쉽고 구현이 명확해서 선호됨 (etcd, Consul 등이 Raft 사용).

> Service discovery 구현 패턴(Consul, Eureka, DNS-based, Kubernetes Service)은 [microservices.md](microservices.md#service-discovery) 참조. etcd/Consul은 합의 알고리즘(Raft) 위에 동작하는 service registry로 활용된다.

## Idempotency 설계

멱등성은 동일한 요청을 여러 번 보내도 결과가 같은 것을 보장한다. 네트워크 재시도, 중복 요청에 필수.

### Idempotency Key 패턴

* 키는 **사용자와 요청 본문에 묶는다**. 묶지 않으면 같은 키를 보낸 다른 사용자가 남의 응답을 받고, 본문이 달라도 옛 응답이 나간다.
* **먼저 insert해서 선점한다**. "조회하고 없으면 insert"는 동시 요청 두 개가 모두 조회를 통과한다.
* 외부 결제 호출은 트랜잭션 밖에서 하고, 결제 행 ID로 만든 고정 키를 상대 API에도 넘긴다.

```typescript
import { createHash } from 'node:crypto';

// 금액과 사용자 ID는 본문으로 받지 않는다 — 금액은 주문에서, 사용자는 인증에서 가져온다
interface PaymentRequest {
  orderId: string;
  paymentMethodId: string;
}

async function processPayment(
  userId: string,
  idempotencyKey: string,
  payload: PaymentRequest
): Promise<PaymentResponse> {
  // 필드를 직접 나열해 JSON 키 순서가 달라도 같은 해시가 나오게 한다
  const requestHash = createHash('sha256')
    .update(JSON.stringify([payload.orderId, payload.paymentMethodId]))
    .digest('hex');
  const isThisKey = and(eq(idempotencyKeys.userId, userId), eq(idempotencyKeys.key, idempotencyKey));

  // 1. 키 선점 + pending 결제 생성 (한 트랜잭션)
  const claim = await db.transaction(async (tx) => {
    // 같은 키의 동시 요청은 앞 트랜잭션이 끝날 때까지 여기서 기다렸다가 0행을 받는다
    const [claimed] = await tx
      .insert(idempotencyKeys)
      .values({ userId, key: idempotencyKey, requestHash })
      .onConflictDoNothing()
      .returning();

    if (!claimed) {
      const [existing] = await tx.select().from(idempotencyKeys).where(isThisKey);
      if (existing.requestHash !== requestHash) {
        throw new BusinessRuleError('Idempotency key was already used with a different request body.'); // 422
      }
      if (existing.responseBody) return { response: existing.responseBody }; // 이전 응답을 그대로 반환

      // 응답이 없으면 처리 중이거나 도중에 죽은 요청이다. 같은 결제 행으로 2단계부터 다시 한다
      const [pending] = await tx.select().from(payments).where(eq(payments.id, existing.resourceId!));
      return { payment: pending };
    }

    const [order] = await tx
      .select()
      .from(orders)
      .where(and(eq(orders.id, payload.orderId), eq(orders.userId, userId)));
    if (!order) throw new NotFoundError('Order', payload.orderId); // 예외가 나면 키 선점도 롤백된다
    if (order.status !== 'submitted') throw new ConflictError('Order is not payable.');

    // 키가 달라도 같은 주문의 이중 결제는 부분 unique index(uq_payments_active_order)가 막는다
    const [payment] = await tx
      .insert(payments)
      .values({ orderId: order.id, userId, amount: order.totalAmount, status: 'pending' })
      .onConflictDoNothing()
      .returning();
    if (!payment) throw new ConflictError('Order already has an active payment.');

    await tx.update(idempotencyKeys).set({ resourceId: payment.id }).where(isThisKey);
    return { payment };
  });

  if (claim.response) return claim.response;
  const { payment } = claim;

  // 2. 외부 결제 호출 (트랜잭션 밖). 타임아웃이면 결과를 모르므로 failed로 바꾸지 않고 예외를 그대로 낸다.
  //    클라이언트가 같은 키로 재시도하거나 대사(reconciliation) 작업이 결과를 확인한다
  const result = await paymentGateway.charge({
    amount: payment.amount,
    paymentMethodId: payload.paymentMethodId,
    idempotencyKey: `payment-${payment.id}`,
    metadata: { paymentId: payment.id }, // 키가 만료된 뒤에도 이 값으로 결제를 찾는다
  });

  // 3. 결과와 응답 저장 (한 트랜잭션). 주문 상태 변경(submitted → paid)과 outbox insert도 여기에 넣는다
  const response: PaymentResponse = { paymentId: payment.id, status: result.status };
  await db.transaction(async (tx) => {
    await tx
      .update(payments)
      .set({ status: result.status, providerPaymentId: result.id })
      .where(and(eq(payments.id, payment.id), eq(payments.status, 'pending')));
    await tx
      .update(idempotencyKeys)
      .set({ statusCode: 200, responseBody: response })
      .where(isThisKey);
  });

  return response;
}

// Fastify route — 인증된 사용자만. paymentSchema에서 idempotency-key 헤더(1~255자)와 본문을 필수로 둔다
app.post<{ Body: PaymentRequest; Headers: { 'idempotency-key': string } }>(
  '/api/payments',
  { preHandler: [app.authenticate], schema: paymentSchema },
  async (request) =>
    processPayment(request.user.sub, request.headers['idempotency-key'], request.body)
);
```

> **결제사의 멱등 키도 만료된다.** Stripe API v1은 [24시간이 지난 키를 지울 수 있고](https://docs.stripe.com/api/idempotent_requests), 지워진 키로 다시 호출하면 새 결제가 된다. 오래된 `pending` 결제는 다시 청구하지 말고, 청구할 때 metadata에 넣은 `payment.id`로 결제사에서 조회해 확정한다.

> 외부 호출이 없는 API라면 1~3을 한 트랜잭션에 넣는다. 키 insert, 비즈니스 변경, 응답 저장이 함께 커밋되므로 "처리 중" 상태가 생기지 않는다. 메시지 소비자의 중복 방지는 [message-queues.md](message-queues.md#outbox-pattern-transactional-outbox)의 `processed_events` 참조.

### DB 스키마

```sql
CREATE TABLE idempotency_keys (
  user_id UUID NOT NULL,
  key VARCHAR(255) NOT NULL,
  request_hash CHAR(64) NOT NULL,
  resource_id UUID,            -- 처리 중인 결제 행. 도중에 죽은 요청을 이어갈 때 쓴다
  status_code INTEGER,
  response_body JSONB,         -- NULL이면 아직 처리 중
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  expires_at TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '24 hours',
  PRIMARY KEY (user_id, key)
);

CREATE INDEX idx_idempotency_expires ON idempotency_keys(expires_at);

-- 주문 하나에 진행 중이거나 성공한 결제는 하나만
CREATE UNIQUE INDEX uq_payments_active_order ON payments(order_id) WHERE status <> 'failed';

-- 만료 처리는 이 정리 작업 하나에만 맡긴다 (24~72시간 보관). 처리 중인 키는 지우지 않는다
DELETE FROM idempotency_keys WHERE expires_at < NOW() AND response_body IS NOT NULL;
```

> PostgreSQL 19부터는 `INSERT … ON CONFLICT (user_id, key) DO SELECT … RETURNING`으로 선점과 기존 행 조회를 한 문장에 할 수 있다. 18 이하에서는 위처럼 두 문장으로 쓴다.

## Distributed Locks

여러 프로세스/서버에서 동시에 접근하면 안 되는 자원을 보호한다.

### Redis SETNX (단일 Redis 인스턴스)

```typescript
import { Redis } from 'ioredis';

const redis = new Redis();

class DistributedLock {
  private readonly prefix = 'lock:';

  async acquire(
    resource: string,
    ttlMs: number = 10000
  ): Promise<string | null> {
    const token = crypto.randomUUID();
    const key = `${this.prefix}${resource}`;

    // SET NX PX — 키가 없을 때만 만료 시간과 함께 설정
    const result = await redis.set(key, token, 'PX', ttlMs, 'NX');

    return result === 'OK' ? token : null;
  }

  async release(resource: string, token: string): Promise<boolean> {
    const key = `${this.prefix}${resource}`;

    // Lua script로 atomic하게 확인 + 삭제
    const script = `
      if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
      else
        return 0
      end
    `;

    const result = await redis.eval(script, 1, key, token);
    return result === 1;
  }

  async withLock<T>(
    resource: string,
    fn: () => Promise<T>,
    ttlMs: number = 10000
  ): Promise<T> {
    const token = await this.acquire(resource, ttlMs);
    if (!token) {
      throw new Error(`Failed to acquire lock for ${resource}`);
    }

    try {
      return await fn();
    } finally {
      await this.release(resource, token);
    }
  }
}

// 사용 예: 제출하지 않고 방치된 주문 취소. 여러 프로세스가 동시에 시도해도 한 번만 처리한다
const lock = new DistributedLock();

async function cancelStaleOrder(orderId: string) {
  await lock.withLock(`order:${orderId}`, async () => {
    // 락은 TTL이 지나면 작업 중에도 풀린다. 상태 조건을 건 UPDATE로 한 번 더 막는다
    const [order] = await db.update(orders)
      .set({ status: 'cancelled' })
      .where(and(eq(orders.id, orderId), eq(orders.status, 'draft')))
      .returning();

    if (!order) return; // 없는 주문이거나 이미 제출·취소됐다

    await releaseStock(order);
  });
}
```

* `withLock`은 락을 못 얻으면 바로 실패한다. 기다려야 하면 재시도 간격과 **대기 상한**을 둔다([caching.md](caching.md#mutex-lock-single-flight)의 `getWithMutex` 참조).
* 이 예처럼 조건부 UPDATE로 끝나는 일이면 락이 없어도 안전하다. 락은 외부 API처럼 DB 조건으로 막을 수 없는 자원에 쓴다.

### Fencing Token

GC pause나 네트워크 지연으로 락이 만료된 뒤에도 옛 보유자가 쓰기를 시도할 수 있다. 락을 얻을 때마다 커지는 번호를 함께 발급하고, 저장소가 더 작은 번호의 쓰기를 거부하게 한다.

```typescript
// 락 획득과 번호 발급을 한 스크립트로 묶는다. 따로 하면 만료된 보유자가 더 큰 번호를 받을 수 있다
const ACQUIRE_WITH_FENCE = `
  if redis.call("set", KEYS[1], ARGV[1], "PX", ARGV[2], "NX") then
    return redis.call("incr", KEYS[2])
  end
  return 0
`;

async function acquireWithFence(resource: string, ttlMs: number) {
  const token = crypto.randomUUID(); // 해제는 lock.release(`{${resource}}`, token)
  // {…}는 Redis Cluster에서 두 키를 같은 슬롯에 두는 hash tag
  const fence = Number(
    await redis.eval(ACQUIRE_WITH_FENCE, 2, `lock:{${resource}}`, `fence:{${resource}}`, token, ttlMs)
  );
  return fence > 0 ? { token, fence } : null;
}

async function saveReport(reportId: string, content: string, fence: number) {
  const [saved] = await db.update(reports)
    .set({ content, fence })
    .where(and(eq(reports.id, reportId), lte(reports.fence, fence))) // 더 새로운 보유자가 썼으면 0행
    .returning({ id: reports.id });
  if (!saved) throw new ConflictError('Lock was taken over by another process.');
}
```

### Redlock (다중 Redis 인스턴스)

단일 Redis가 SPOF가 될 수 있으므로, 3~5개의 독립 Redis 인스턴스에 대해 과반수 이상 lock을 획득해야 한다.

`redlock` 패키지는 2022년 5.0.0-beta.2 이후 갱신이 없다. ioredis 5 이상을 지원하는 포크 `@sesamecare-oss/redlock`을 쓴다(`package.json`의 license가 `UNLICENSED`로 적혀 있으니 도입 전에 라이선스를 확인한다).

```typescript
import { Redlock } from '@sesamecare-oss/redlock';
import { Redis } from 'ioredis';

const redisInstances = [
  new Redis({ host: 'redis-1', port: 6379 }),
  new Redis({ host: 'redis-2', port: 6379 }),
  new Redis({ host: 'redis-3', port: 6379 }),
];

const redlock = new Redlock(redisInstances, {
  driftFactor: 0.01,
  retryCount: 3,
  retryDelay: 200,
  retryJitter: 100,
});

async function criticalSection(resourceId: string) {
  // using()은 작업이 길어지면 TTL을 자동으로 연장하고, 연장에 실패하면 signal을 abort한다
  await redlock.using([`lock:${resourceId}`], 10000, async (signal) => {
    // critical section — signal을 넘겨 락을 잃으면 작업을 멈춘다
    await doWork(resourceId, signal);
  });
}
```

> **주의**: Martin Kleppmann의 Redlock 비판 — clock drift, GC pause 등으로 lock이 깨질 수 있다. 정말 critical한 경우에는 위 fencing token과 함께 사용하거나, DB 레벨 lock을 병행하라.

## Leader Election 패턴

여러 인스턴스 중 하나만 특정 작업(cron, migration 등)을 수행해야 할 때.

### Redis 기반 Leader Election

* 리더가 아닌 인스턴스는 **계속 재시도**해야 리더가 죽었을 때 이어받는다.
* 갱신에 실패한 리더는 **하던 작업을 멈춰야** 한다. 멈추지 않으면 새 리더와 동시에 일한다.

```typescript
import { setTimeout as sleep } from 'node:timers/promises';

class LeaderElection {
  private readonly key: string;
  private readonly instanceId = crypto.randomUUID();

  constructor(key: string, private readonly ttlMs: number = 30000) {
    this.key = `leader:${key}`;
  }

  // stop이 abort될 때까지 리더가 되기를 시도하고, 리더인 동안 onLeader를 실행한다.
  // onLeader는 signal이 abort될 때까지 도는 루프여야 한다 — 돌아오면 리더를 내려놓고 다시 선출한다
  async run(onLeader: (signal: AbortSignal) => Promise<void>, stop: AbortSignal): Promise<void> {
    while (!stop.aborted) {
      const result = await redis
        .set(this.key, this.instanceId, 'PX', this.ttlMs, 'NX')
        .catch(() => null);
      if (result === 'OK') await this.lead(onLeader, stop);

      await sleep(this.ttlMs / 3, undefined, { signal: stop }).catch(() => {});
    }
  }

  private async lead(onLeader: (signal: AbortSignal) => Promise<void>, stop: AbortSignal) {
    const lost = new AbortController();

    // TTL의 1/3 간격으로 갱신. 실패하거나 응답이 없으면 키가 만료되기 전에 스스로 물러난다
    const timer = setInterval(async () => {
      const timeout = sleep(this.ttlMs / 4, false);
      const renewed = await Promise.race([this.renew(), timeout]).catch(() => false);
      if (!renewed) lost.abort();
    }, this.ttlMs / 3);

    try {
      await onLeader(AbortSignal.any([stop, lost.signal]));
    } catch (err) {
      console.error('Leader task failed:', err);
    } finally {
      clearInterval(timer);
      await this.resign().catch(() => {}); // 실패해도 TTL이 지나면 풀린다
    }
  }

  private async renew(): Promise<boolean> {
    const script = `
      if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("pexpire", KEYS[1], ARGV[2])
      end
      return 0
    `;
    return (await redis.eval(script, 1, this.key, this.instanceId, this.ttlMs)) === 1;
  }

  private async resign(): Promise<void> {
    const script = `
      if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
      end
      return 0
    `;
    await redis.eval(script, 1, this.key, this.instanceId);
  }
}

// 사용: 하나의 인스턴스만 cron 실행
const election = new LeaderElection('cron-scheduler');
const shutdown = new AbortController();

const leaderLoop = election.run(async (signal) => {
  console.log('I am the leader, running scheduled tasks');
  while (!signal.aborted) {
    await runScheduledTasks(signal);
    await sleep(60_000, undefined, { signal }).catch(() => {});
  }
}, shutdown.signal);

// Graceful shutdown 시 — 작업을 멈추고 리더 키를 돌려준다. Redis 연결은 이 뒤에 닫는다
process.on('SIGTERM', async () => {
  shutdown.abort();
  await leaderLoop;
});
```

> 리더가 바뀌는 순간 두 인스턴스가 잠깐 겹칠 수 있다. 작업은 멱등하게 짠다. 정해진 시각에 한 번 실행하는 일이면 리더 선출 대신 BullMQ의 [`upsertJobScheduler`](message-queues.md#반복-작업-cron)로 충분하다.

## 실무 가이드라인

### 언제 분산 시스템 패턴을 적용하는가

1. **단일 서버로 충분한가?** → 충분하면 쓰지 마라. 복잡성만 증가.
2. **Idempotency**: 결제, 주문 등 부작용이 있는 모든 API에 기본 적용
3. **Distributed Lock**: DB lock으로 충분하면 DB lock을 써라. Redis lock은 DB 외부 자원 보호 시
4. **Leader Election**: 다중 인스턴스에서 단일 실행이 필요한 cron, batch job에만
5. **Consensus**: 직접 구현하지 마라. etcd, Consul 등 검증된 솔루션 사용

### 분산 시스템 설계 원칙

* **Fail gracefully**: 부분 실패를 전제로 설계
* **Idempotency first**: 모든 상태 변경 API는 멱등하게
* **Timeout everywhere**: 모든 외부 호출에 timeout 설정
* **Observe everything**: 분산 환경에서는 관찰 가능성이 생명
* **Simple > Clever**: 간단한 해결책이 유지보수 가능한 해결책

---

## Related

- [microservices.md](microservices.md) — 마이크로서비스 통신·Service Discovery
- [message-queues.md](message-queues.md) — 이벤트 기반 통신·Saga orchestration
- [resilience.md](resilience.md) — Circuit Breaker·Retry
- [caching.md](caching.md) — 분산 캐시 일관성
