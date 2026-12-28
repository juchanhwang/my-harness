# Data Patterns

## 목차

1. [CQRS (Command Query Responsibility Segregation)](#cqrs-command-query-responsibility-segregation)
2. [Event Sourcing](#event-sourcing)
3. [Materialized Views (PostgreSQL)](#materialized-views-postgresql)
4. [ETL vs ELT](#etl-vs-elt)
5. [Change Data Capture (CDC)](#change-data-capture-cdc)
6. [실무 가이드라인](#실무-가이드라인)

## CQRS (Command Query Responsibility Segregation)

읽기(Query)와 쓰기(Command)를 분리하여 각각 최적화.

```
Command Side (Write):                Query Side (Read):
┌──────────┐    ┌──────────┐        ┌──────────┐    ┌──────────────┐
│ Command  │───→│ Domain   │        │ Query    │───→│ Read Model   │
│ Handler  │    │ Model    │        │ Handler  │    │ (Optimized)  │
└──────────┘    └─────┬────┘        └──────────┘    └──────┬───────┘
                      │                                     │
                ┌─────▼────┐                          ┌─────▼────┐
                │ Write DB │───── Sync/Event ────────→│ Read DB  │
                └──────────┘                          └──────────┘
```

```typescript
// Command (쓰기) — 비즈니스 규칙 적용
interface CreateOrderCommand {
  userId: string;
  items: Array<{ productId: string; quantity: number }>;
}

// Order·Repository·DomainError는 domain-driven-design.md의 예시와 같다
class CreateOrderHandler {
  constructor(
    private readonly userService: UserService,
    private readonly productService: ProductService,
    private readonly orderRepo: OrderRepository,
  ) {}

  async execute(command: CreateOrderCommand): Promise<string> {
    // 도메인 규칙 검증
    const user = await this.userService.getById(command.userId); // 없으면 NotFoundError
    if (!user.isActive) throw new DomainError('Inactive user');

    // Aggregate 생성
    const order = Order.create(command.userId);
    const prices = await this.productService.getPrices(command.items.map((i) => i.productId));
    for (const { productId, quantity } of command.items) {
      const price = prices.get(productId);
      if (price === undefined) throw new NotFoundError('Product', productId);
      order.addItem(productId, quantity, price);
    }

    await this.orderRepo.save(order);
    return order.id;
  }
}

// Query (읽기) — 표현 최적화, 도메인 규칙 없음
interface OrderListQuery {
  userId: string;
  status?: string;
  page: number;
  limit: number;
}

class OrderListHandler {
  async execute(query: OrderListQuery): Promise<OrderListView> {
    // 읽기 전용 뷰에서 직접 조회 (JOIN, 비정규화된 데이터)
    const orders = await db.execute<OrderListRow>(sql`
      SELECT
        o.id, o.status, o.total_amount,
        o.created_at,
        json_agg(json_build_object(
          'productName', p.name,
          'quantity', oi.quantity,
          'price', oi.price
        )) as items
      FROM order_read_view o
      JOIN order_item_view oi ON oi.order_id = o.id
      JOIN product_view p ON p.id = oi.product_id
      WHERE o.user_id = ${query.userId}
      ${query.status ? sql`AND o.status = ${query.status}` : sql``}
      -- 뷰에는 PK가 없어 GROUP BY o.id만 쓰면 42803 오류가 난다. SELECT한 컬럼을 모두 적는다
      GROUP BY o.id, o.status, o.total_amount, o.created_at
      ORDER BY o.created_at DESC
      LIMIT ${query.limit} OFFSET ${(query.page - 1) * query.limit}
    `);

    return { orders: orders.rows, page: query.page };
  }
}
```

### 언제 CQRS를 적용하는가

* 읽기/쓰기 비율이 극단적으로 다를 때 (읽기 >>> 쓰기)
* 읽기 모델과 쓰기 모델이 매우 다를 때
* 읽기 성능이 중요할 때

> 주의: 단순 CRUD에는 과도함. 복잡한 도메인에서만.

## Event Sourcing

상태를 저장하는 대신 **상태 변경 이벤트**를 순서대로 저장.

> **트랜잭션 API 동작 원리·격리 수준·lock 사용법·pessimistic vs optimistic concurrency 일반 이론**은 [database.md](database.md#6-transaction-isolation-levels)에 정식 정의가 있다. 아래 `EventStore.append()`는 Event Store 고유의 version check를 PK 제약으로 한다.

```typescript
// 이벤트 정의 — JSONB에 저장하므로 Date 대신 ISO 문자열을 쓴다 (Date는 읽을 때 문자열로 바뀐다)
type OrderEvent =
  | { type: 'OrderCreated'; data: { userId: string; createdAt: string } }
  | { type: 'ItemAdded'; data: { productId: string; quantity: number; price: number } }
  | { type: 'ItemRemoved'; data: { productId: string } }
  | { type: 'OrderSubmitted'; data: { submittedAt: string } }
  | { type: 'OrderCancelled'; data: { reason: string; cancelledAt: string } };

const eventsTable = pgTable('events', {
  aggregateId: uuid('aggregate_id').notNull(),
  version: integer('version').notNull(),
  eventType: varchar('event_type', { length: 100 }).$type<OrderEvent['type']>().notNull(),
  data: jsonb('data').$type<OrderEvent['data']>().notNull(), // 객체 그대로 저장한다
  createdAt: timestamp('created_at', { withTimezone: true }).defaultNow().notNull(),
}, (table) => [
  // 동시 append를 막는 것은 이 제약이다. MAX(version)을 읽고 비교하는 것만으로는 둘 다 통과한다
  primaryKey({ columns: [table.aggregateId, table.version] }),
]);

// Event Store
class EventStore {
  async append(aggregateId: string, events: OrderEvent[], expectedVersion: number): Promise<void> {
    if (events.length === 0) return;
    try {
      // 한 INSERT라 전부 저장되거나 전부 실패한다. outbox 기록도 필요하면 트랜잭션으로 묶는다
      await db.insert(eventsTable).values(events.map((event, i) => ({
        aggregateId,
        version: expectedVersion + i + 1,
        eventType: event.type,
        data: event.data,
      })));
    } catch (err) {
      // 같은 버전이 이미 있다 = 읽은 뒤에 다른 요청이 먼저 append했다
      if (pgErrorCode(err) === '23505') throw new ConcurrencyError('Aggregate was modified.');
      throw err;
    }
  }

  async getEvents(aggregateId: string, afterVersion = 0): Promise<OrderEvent[]> {
    const rows = await db.select()
      .from(eventsTable)
      .where(and(eq(eventsTable.aggregateId, aggregateId), gt(eventsTable.version, afterVersion)))
      .orderBy(asc(eventsTable.version));
    return rows.map(r => ({ type: r.eventType, data: r.data }) as OrderEvent);
  }
}

// Aggregate 복원 (이벤트 리플레이). 상태를 저장하는 domain-driven-design.md의 Order와는 다른 모델이다
class EventSourcedOrder {
  version = 0;

  constructor(
    readonly id: string,
    private state: OrderState = { status: 'draft', items: [], totalAmount: 0 },
  ) {}

  static fromSnapshot(id: string, version: number, state: OrderState): EventSourcedOrder {
    const order = new EventSourcedOrder(id, state);
    order.version = version;
    return order;
  }

  getState(): OrderState { return this.state; }

  apply(event: OrderEvent): void {
    this.version++;
    switch (event.type) {
      case 'OrderCreated':
        this.state.status = 'draft';
        break;
      case 'ItemAdded':
        this.state.items.push({
          productId: event.data.productId,
          quantity: event.data.quantity,
          price: event.data.price,
        });
        this.recalculate();
        break;
      case 'ItemRemoved':
        this.state.items = this.state.items.filter(i => i.productId !== event.data.productId);
        this.recalculate();
        break;
      case 'OrderSubmitted':
        this.state.status = 'submitted';
        break;
      case 'OrderCancelled':
        this.state.status = 'cancelled';
        break;
      default: {
        const unhandled: never = event; // 이벤트를 추가하고 case를 빠뜨리면 컴파일 오류가 난다
        throw new Error(`Unhandled event: ${JSON.stringify(unhandled)}`);
      }
    }
  }

  private recalculate(): void {
    this.state.totalAmount = this.state.items.reduce((sum, i) => sum + i.price * i.quantity, 0);
  }
}
```

### Snapshot 최적화

이벤트가 많아지면 리플레이가 느려짐 → 주기적으로 스냅샷 저장.

```typescript
async function loadAggregate(aggregateId: string): Promise<EventSourcedOrder> {
  // 마지막 스냅샷부터 로드 (snapshots: PK (aggregate_id, version), state JSONB)
  const [snapshot] = await db.select()
    .from(snapshots)
    .where(eq(snapshots.aggregateId, aggregateId))
    .orderBy(desc(snapshots.version))
    .limit(1);

  const order = snapshot
    ? EventSourcedOrder.fromSnapshot(aggregateId, snapshot.version, snapshot.state)
    : new EventSourcedOrder(aggregateId);

  const events = await eventStore.getEvents(aggregateId, order.version);
  for (const event of events) {
    order.apply(event);
  }
  if (order.version === 0) throw new NotFoundError('Order', aggregateId);

  // 스냅샷 뒤로 100개 넘게 쌓였으면 새로 저장한다.
  // version % 100 === 0은 이벤트를 한 번에 여러 개 append하면 건너뛴다
  if (order.version - (snapshot?.version ?? 0) >= 100) {
    await db.insert(snapshots)
      .values({ aggregateId, version: order.version, state: order.getState() })
      .onConflictDoNothing(); // 다른 요청이 먼저 저장했다
  }

  return order;
}
```

## Materialized Views (PostgreSQL)

쿼리 결과를 테이블로 저장하여 읽기 성능 최적화.

```sql
-- Materialized View 생성
CREATE MATERIALIZED VIEW order_summary AS
SELECT
  u.id as user_id,
  u.name as user_name,
  COUNT(o.id) as total_orders,
  SUM(o.total_amount) as total_spent,
  MAX(o.created_at) as last_order_at
FROM users u
LEFT JOIN orders o ON o.user_id = u.id
GROUP BY u.id, u.name;

-- 유니크 인덱스 (CONCURRENTLY 갱신에 필요)
CREATE UNIQUE INDEX idx_order_summary_user ON order_summary(user_id);

-- 갱신 (전체 재계산)
REFRESH MATERIALIZED VIEW order_summary;

-- 동시 접근 가능한 갱신 (서비스 중단 없음)
REFRESH MATERIALIZED VIEW CONCURRENTLY order_summary;
```

```typescript
// 주기적 갱신 (BullMQ) — connection·producerConnection은 message-queues.md 참고
const refreshQueue = new Queue('refresh-views', { connection: producerConnection });
await refreshQueue.upsertJobScheduler(
  'refresh-order-summary',
  { every: 300_000 }, // 5분마다
  { name: 'refresh-views' },
);

const worker = new Worker('refresh-views', async () => {
  await db.execute(sql`
    REFRESH MATERIALIZED VIEW CONCURRENTLY order_summary
  `);
}, { connection });
worker.on('error', (err) => console.error('Worker error:', err.message));
```

PostgreSQL 17부터 갱신이 제한된 `search_path`로 실행된다. 뷰가 부르는 함수가 테이블을 스키마 없이 참조하면 실패하므로 함수에 `SET search_path = public`을 붙인다.

## ETL vs ELT

|       | ETL                        | ELT                           |
| ----- | -------------------------- | ----------------------------- |
| 순서    | Extract → Transform → Load | Extract → Load → Transform    |
| 변환 위치 | 중간 서버                      | 목적지 DB 내부                     |
| 적합    | 정형 데이터, 레거시 DW             | 클라우드 DW (BigQuery, Snowflake) |
| 장점    | 목적지 부하 적음                  | 원본 데이터 보존, 유연한 변환             |

## Change Data Capture (CDC)

DB 변경사항을 실시간으로 감지하여 다른 시스템에 전파.

### PostgreSQL Logical Replication

```sql
-- Publication 생성 (원본 DB)
CREATE PUBLICATION order_changes FOR TABLE orders, order_items;

-- Subscription 생성 (대상 DB)
CREATE SUBSCRIPTION order_sync
  CONNECTION 'host=source-db dbname=app'
  PUBLICATION order_changes;

-- 앱이 직접 읽을 때 쓰는 slot (아래 예시). 한 번만 만든다
SELECT pg_create_logical_replication_slot('order_slot', 'pgoutput');
```

* 원본 DB에 `wal_level = logical`이 필요하다(재시작 필요). PostgreSQL 19부터는 `replica`에서도 slot을 만들면 자동으로 켜진다.
* **slot을 읽지 않으면 WAL이 계속 쌓여 디스크가 찬다.** `max_slot_wal_keep_size`로 상한을 두고 `pg_replication_slots`를 감시한다. PostgreSQL 18부터는 `idle_replication_slot_timeout`도 있다.

### WAL 기반 CDC (Debezium 개념)

```typescript
// pg-logical-replication으로 변경 감지
import { LogicalReplicationService, PgoutputPlugin, type Pgoutput } from 'pg-logical-replication';

const plugin = new PgoutputPlugin({
  protoVersion: 1,
  publicationNames: ['order_changes'],
});

// 연결이 끊기거나 처리에 실패하면 돌아온다. 간격을 두고 다시 호출하면 마지막 ack 뒤부터 다시 받는다.
// service를 재사용하면 「받은 위치」부터 시작해 실패한 변경을 건너뛰므로 매번 새로 만든다
async function consumeChanges(): Promise<void> {
  const service = new LogicalReplicationService({ connectionString: 'postgresql://...' }, {
    // 기본값은 받자마자 ack라 처리에 실패한 변경이 유실된다. auto: false만 주면 10초 타이머가 ack한다
    acknowledge: { auto: false, timeoutSeconds: 0 },
    flowControl: { enabled: true }, // 앞 핸들러가 끝난 뒤 다음 메시지를 받는다
  });
  let processedLsn = '0/00000000';
  let failed = false;

  service.on('data', async (_lsn: string, log: Pgoutput.Message) => {
    if (failed) return; // 뒤의 변경을 ack하면 실패한 변경까지 처리한 것이 된다
    try {
      // 같은 변경이 다시 올 수 있다 → 멱등하게 반영한다
      if (log.tag === 'insert' || log.tag === 'update') await upsertReadModel(log.relation.name, log.new);
      // 기본 replica identity에서 log.old는 null이고 PK만 log.key로 온다
      if (log.tag === 'delete') await deleteFromReadModel(log.relation.name, log.key);
      if (log.tag === 'commit' && log.commitEndLsn) {
        processedLsn = log.commitEndLsn;
        await service.acknowledge(processedLsn); // 트랜잭션을 다 처리한 뒤에만 ack
      }
    } catch (err) {
      failed = true;
      console.error('CDC handler failed:', err);
      await service.stop();
    }
  });
  // 서버가 요구하면 처리한 위치로 답한다. 답하지 않으면 wal_sender_timeout(60초)에 끊긴다
  service.on('heartbeat', (_lsn, _timestamp, shouldRespond) => {
    if (shouldRespond) void service.acknowledge(processedLsn);
  });
  service.on('error', (err) => console.error('Replication error:', err.message));

  await service.subscribe(plugin, 'order_slot');
}
```

### 간단한 Polling 기반 CDC

`updated_at > 마지막 시각`만 조회하면 **늦게 커밋된 트랜잭션의 변경을 영구히 놓친다**(`updated_at`은 커밋 시각이 아니다). DELETE도 감지하지 못한다. [Outbox](message-queues.md#outbox-pattern-transactional-outbox)나 WAL CDC를 먼저 고려하고, 아래 방식은 재처리와 DELETE 누락을 받아들일 수 있을 때만 쓴다.

```typescript
// updated_at 기반 polling — setInterval은 겹쳐 실행되므로 upsertJobScheduler로 돌린다
async function pollChanges(): Promise<void> {
  // 커서를 메모리에만 두면 재시작할 때 처음부터 다시 돈다
  const [cursor] = await db.select().from(syncCursors).where(eq(syncCursors.name, 'orders'));
  // 5분을 겹쳐 읽는다 — 가장 긴 쓰기 트랜잭션보다 길어야 한다
  const since = new Date((cursor?.lastSync.getTime() ?? 0) - 5 * 60_000);

  const changes = await db.select()
    .from(orders)
    .where(gt(orders.updatedAt, since))
    .orderBy(asc(orders.updatedAt));

  for (const order of changes) {
    await syncToReadModel(order); // 같은 행이 여러 번 온다 → upsert로 멱등하게
  }

  const lastSync = changes.at(-1)?.updatedAt;
  if (!lastSync) return;
  await db.insert(syncCursors)
    .values({ name: 'orders', lastSync })
    .onConflictDoUpdate({ target: syncCursors.name, set: { lastSync } });
}
```

## 실무 가이드라인

| 패턴                | 사용 시점           | 주의                    |
| ----------------- | --------------- | --------------------- |
| CQRS              | 읽기/쓰기 모델이 다를 때  | 복잡도 증가, 간단한 CRUD에는 과도 |
| Event Sourcing    | 감사 추적, 시간 여행 필요 | 스냅샷 필수, 스키마 진화 어려움    |
| Materialized View | 복잡한 집계 쿼리 최적화   | 갱신 지연 허용 필요           |
| CDC               | 시스템 간 실시간 동기화   | WAL 기반이 가장 안정적        |

1. **CQRS 없이 Event Sourcing은 없다**: Event Sourcing은 항상 CQRS와 함께
2. **Event Sourcing은 최후의 수단**: 정말 필요한 도메인(감사 추적, 이력 관리)에만
3. **Materialized View로 시작**: CQRS보다 간단, 대부분의 읽기 최적화에 충분
4. **CDC는 Outbox와 함께**: Outbox pattern + CDC = 안정적 이벤트 전파

---

## Related

- [database.md](database.md) — Transaction API·Isolation Level
- [domain-driven-design.md](domain-driven-design.md) — Aggregate·Repository 패턴
- [distributed-systems.md](distributed-systems.md) — Saga·Idempotency·Event Sourcing
- [drizzle-orm.md](drizzle-orm.md) — Drizzle 기반 Event Store 구현
