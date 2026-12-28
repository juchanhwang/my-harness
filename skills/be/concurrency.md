# Concurrency

## 목차

1. [Race Condition 패턴 & 방지](#race-condition-패턴--방지)
2. [Optimistic vs Pessimistic Locking](#optimistic-vs-pessimistic-locking)
3. [PostgreSQL Advisory Locks](#postgresql-advisory-locks)
4. [Mutex & Semaphore (Node.js)](#mutex--semaphore-nodejs)
5. [Deadlock Detection & Prevention](#deadlock-detection--prevention)
6. [실무 가이드라인](#실무-가이드라인)

## Race Condition 패턴 & 방지

### 전형적 Race Condition: Check-then-Act

```typescript
// ❌ Race condition: 두 요청이 동시에 check을 통과할 수 있음
async function withdrawBalance(userId: string, amount: number) {
  const user = await db.query.users.findFirst({
    where: eq(users.id, userId),
  });

  if (user!.balance >= amount) {
    // 이 사이에 다른 요청이 balance를 변경할 수 있음
    await db.update(users)
      .set({ balance: user!.balance - amount })
      .where(eq(users.id, userId));
  }
}

// ✅ Atomic update로 해결
async function withdrawBalanceSafe(userId: string, amount: number) {
  assertPositive(amount); // 음수 금액은 잔액을 늘린다

  const result = await db.update(users)
    .set({ balance: sql`${users.balance} - ${amount}` })
    .where(
      and(
        eq(users.id, userId),
        gte(users.balance, amount) // WHERE 조건으로 체크
      )
    )
    .returning({ balance: users.balance });

  if (result.length === 0) {
    throw new BusinessRuleError('Insufficient balance.'); // 422
  }
  return result[0];
}

function assertPositive(value: number): void {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new BadRequestError('Value must be a positive integer.');
  }
}

// ✅ 여러 상품의 재고 차감 — 주문 저장과 같은 트랜잭션(tx)에서 실행하고, 하나라도 0행이면 전부 롤백한다
async function reserveStock(tx: Tx, items: Array<{ productId: string; quantity: number }>) {
  // 상품 ID 순으로 처리해야 상품 순서가 다른 두 주문이 deadlock에 걸리지 않는다
  const sorted = items.toSorted((a, b) => (a.productId < b.productId ? -1 : 1));

  for (const { productId, quantity } of sorted) {
    assertPositive(quantity);
    const updated = await tx.update(products)
      .set({ stock: sql`${products.stock} - ${quantity}` })
      .where(and(eq(products.id, productId), gte(products.stock, quantity)))
      .returning({ id: products.id });

    if (updated.length === 0) {
      throw new BusinessRuleError(`Insufficient stock for product ${productId}.`);
    }
  }
}
```

### Read-Modify-Write Race

```typescript
// ❌ Race: 두 요청이 같은 counter 값을 읽고 각각 +1
async function incrementCounter(key: string) {
  const record = await db.query.counters.findFirst({ where: eq(counters.key, key) });
  await db.update(counters)
    .set({ value: record!.value + 1 })
    .where(eq(counters.key, key));
}

// ✅ DB atomic operation
async function incrementCounterSafe(key: string) {
  await db.update(counters)
    .set({ value: sql`value + 1` })
    .where(eq(counters.key, key));
}

// ✅ Redis atomic operation
await redis.incr('counter:page_views');
await redis.hincrby('user:123', 'login_count', 1);
```

## Optimistic vs Pessimistic Locking

### Optimistic Locking (version/timestamp 기반)

충돌이 드문 경우에 적합. Lock을 잡지 않고, 커밋 시 충돌을 감지.

```typescript
// 스키마에 version 컬럼 추가
// version INTEGER NOT NULL DEFAULT 1

async function updateProduct(
  productId: string,
  data: UpdateProductInput,
  expectedVersion: number
) {
  const result = await db.update(products)
    .set({
      ...data,
      version: expectedVersion + 1,
      updatedAt: new Date(),
    })
    .where(
      and(
        eq(products.id, productId),
        eq(products.version, expectedVersion) // 버전 확인
      )
    )
    .returning();

  if (result.length === 0) {
    // 돌려받은 행 수로 판정한다 (node-postgres 결과에는 rowsAffected가 없다)
    throw new ConflictError(
      'Product was modified by another request. Please retry.'
    );
  }

  return result[0];
}

// 재시도 로직 — 매번 다시 읽고 다시 계산한다.
// 사용자가 화면에서 본 버전으로 수정하는 요청이면 재시도하지 않고 409로 알린다(남의 수정을 덮어쓴다)
async function updateProductWithRetry(
  productId: string,
  updater: (product: Product) => UpdateProductInput,
  maxRetries: number = 3
) {
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    const product = await db.query.products.findFirst({
      where: eq(products.id, productId),
    });

    if (!product) throw new NotFoundError('Product', productId);

    try {
      return await updateProduct(productId, updater(product), product.version);
    } catch (err) {
      if (err instanceof ConflictError && attempt < maxRetries - 1) {
        await new Promise((r) => setTimeout(r, 50 * (attempt + 1)));
        continue;
      }
      throw err;
    }
  }
}
```

### Pessimistic Locking (SELECT FOR UPDATE)

충돌이 빈번한 경우에 적합. Row-level lock을 명시적으로 잡음.

```typescript
// PostgreSQL SELECT FOR UPDATE
async function transferMoney(
  fromUserId: string,
  toUserId: string,
  amount: number
) {
  assertPositive(amount); // 음수 금액이면 상대 계좌에서 돈을 빼 온다
  if (fromUserId === toUserId) throw new BusinessRuleError('Cannot transfer to the same account.');

  await db.transaction(async (tx) => {
    // 락을 끝없이 기다리지 않는다. SET LOCAL이라 이 트랜잭션에만 적용된다
    await tx.execute(sql`SET LOCAL lock_timeout = '5s'`);

    // 두 계좌를 ID 순으로 lock (deadlock 방지)
    const locked = await tx.select()
      .from(accounts)
      .where(inArray(accounts.userId, [fromUserId, toUserId]))
      .orderBy(asc(accounts.userId))
      .for('update');

    const fromAccount = locked.find(a => a.userId === fromUserId);
    const toAccount = locked.find(a => a.userId === toUserId);

    if (!fromAccount) throw new NotFoundError('Account', fromUserId);
    if (!toAccount) throw new NotFoundError('Account', toUserId);
    if (fromAccount.balance < amount) throw new BusinessRuleError('Insufficient balance.');

    await tx.update(accounts)
      .set({ balance: sql`${accounts.balance} - ${amount}` })
      .where(eq(accounts.userId, fromUserId));
    await tx.update(accounts)
      .set({ balance: sql`${accounts.balance} + ${amount}` })
      .where(eq(accounts.userId, toUserId));
  });
}
```

### FOR UPDATE 변형

```sql
-- FOR UPDATE: 행을 lock, 다른 트랜잭션은 대기
SELECT * FROM orders WHERE id = '123' FOR UPDATE;

-- FOR UPDATE NOWAIT: lock 획득 실패 시 즉시 에러
SELECT * FROM orders WHERE id = '123' FOR UPDATE NOWAIT;

-- FOR UPDATE SKIP LOCKED: lock된 행은 건너뜀 (job queue 패턴)
SELECT * FROM tasks
WHERE status = 'pending'
ORDER BY created_at
LIMIT 1
FOR UPDATE SKIP LOCKED;

-- FOR SHARE: 읽기 lock (다른 트랜잭션도 읽기 가능, 쓰기는 대기)
SELECT * FROM products WHERE id = '123' FOR SHARE;
```

## PostgreSQL Advisory Locks

테이블/행이 아닌 **임의의 리소스**에 대해 lock을 잡는 기능.

```typescript
// Advisory lock으로 job 중복 실행 방지 — 끝날 때까지 트랜잭션이 열려 있으므로 짧은 DB 작업에만 쓴다
async function runExclusiveJob(jobName: string, fn: (tx: Tx) => Promise<void>) {
  await db.transaction(async (tx) => {
    // try_advisory_xact_lock: 트랜잭션 종료 시 자동 해제
    // hashtextextended: 문자열을 bigint lock key로 변환 (PostgreSQL 내장)
    const { rows: [result] } = await tx.execute<{ locked: boolean }>(
      sql`SELECT pg_try_advisory_xact_lock(hashtextextended(${jobName}, 0)) AS locked`
    );

    if (!result?.locked) {
      console.log(`Job ${jobName} is already running, skipping`);
      return;
    }

    await fn(tx);
  });
}

// Session-level advisory lock (트랜잭션 밖에서도 유지) — 긴 작업용
async function runLongExclusiveJob(jobName: string, fn: (signal: AbortSignal) => Promise<void>) {
  // 락은 잡은 커넥션에서만 풀린다. db.execute()는 매번 다른 커넥션을 쓸 수 있으므로 하나를 고정한다
  const client = await pool.connect();
  const lost = new AbortController();
  client.on('error', (err) => lost.abort(err)); // 커넥션이 끊기면 락도 풀린다 → 작업을 멈춘다

  try {
    const { rows } = await client.query<{ locked: boolean }>(
      'SELECT pg_try_advisory_lock(hashtextextended($1, 0)) AS locked', [jobName]
    );
    if (rows[0]?.locked) await fn(lost.signal);
  } finally {
    client.release(true); // 커넥션을 닫아 락을 확실히 푼다 (pool에 돌려놓지 않는다)
  }
}
```

> 세션 락은 PgBouncer 같은 **트랜잭션 모드 pooler를 거치면 쓸 수 없다**. 쿼리마다 서버 커넥션이 바뀐다.

## Mutex & Semaphore (Node.js)

Node.js는 single-threaded지만, async 작업 간 순서 보장이 필요한 경우.

> **자기 프로세스 안에서만** 동작한다. 인스턴스가 둘 이상이면 잔액·재고는 앞의 조건부 UPDATE나 row lock으로, 외부 자원은 [분산 락](distributed-systems.md#distributed-locks)으로 지킨다.

### Async Mutex

```typescript
class AsyncMutex {
  private locked = false;
  private waitQueue: Array<() => void> = [];

  async acquire(): Promise<void> {
    if (!this.locked) {
      this.locked = true;
      return;
    }

    return new Promise<void>((resolve) => {
      this.waitQueue.push(resolve);
    });
  }

  release(): void {
    if (this.waitQueue.length > 0) {
      const next = this.waitQueue.shift()!;
      next(); // 다음 대기자에게 lock 전달
    } else {
      this.locked = false;
    }
  }

  async withLock<T>(fn: () => Promise<T>): Promise<T> {
    await this.acquire();
    try {
      return await fn();
    } finally {
      this.release();
    }
  }
}

// 사용: 같은 사용자의 동시 요청 직렬화
const userMutexes = new Map<string, { mutex: AsyncMutex; users: number }>();

async function withUserLock<T>(userId: string, fn: () => Promise<T>): Promise<T> {
  const entry = userMutexes.get(userId) ?? { mutex: new AsyncMutex(), users: 0 };
  userMutexes.set(userId, entry);
  entry.users++;
  try {
    return await entry.mutex.withLock(fn);
  } finally {
    // 쓰는 요청이 없으면 지운다. 지우지 않으면 Map이 사용자 수만큼 계속 커진다
    if (--entry.users === 0) userMutexes.delete(userId);
  }
}

app.post<{ Body: { toUserId: string; amount: number } }>(
  '/api/transfer',
  { preHandler: [app.authenticate], schema: transferSchema },
  async (request, reply) => {
    const userId = request.user.sub; // 보내는 사람은 body가 아니라 인증 토큰에서 가져온다
    const { toUserId, amount } = request.body;

    await withUserLock(userId, () => transferMoney(userId, toUserId, amount));

    return reply.status(204).send();
  }
);
```

### Async Semaphore

동시 실행 수를 제한.

```typescript
class AsyncSemaphore {
  private permits: number;
  private waitQueue: Array<() => void> = [];

  constructor(permits: number) {
    this.permits = permits;
  }

  async acquire(): Promise<void> {
    if (this.permits > 0) {
      this.permits--;
      return;
    }

    return new Promise<void>((resolve) => {
      this.waitQueue.push(resolve);
    });
  }

  release(): void {
    if (this.waitQueue.length > 0) {
      const next = this.waitQueue.shift()!;
      next();
    } else {
      this.permits++;
    }
  }

  async withPermit<T>(fn: () => Promise<T>): Promise<T> {
    await this.acquire();
    try {
      return await fn();
    } finally {
      this.release();
    }
  }
}

// 사용: 외부 API 동시 호출 수 제한
const apiSemaphore = new AsyncSemaphore(10); // 최대 10개 동시 요청

async function callExternalApi(data: unknown) {
  return apiSemaphore.withPermit(async () => {
    const response = await fetch('https://external-api.com/endpoint', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      signal: AbortSignal.timeout(10_000), // 응답이 없으면 permit을 영원히 쥐게 된다
    });
    if (!response.ok) throw new Error(`External API responded with ${response.status}`);
    return await response.json(); // 본문까지 받은 뒤 permit을 돌려준다
  });
}

// 100개 요청을 10개씩 동시 처리
const results = await Promise.all(
  items.map(item => callExternalApi(item))
);
```

## Deadlock Detection & Prevention

### Deadlock 시나리오

```
Transaction A: lock row 1 → try lock row 2 (wait)
Transaction B: lock row 2 → try lock row 1 (wait)
→ 서로 영원히 대기 = Deadlock
```

### 방지 전략

1. **일관된 lock 순서**: 항상 같은 순서로 리소스를 lock. 위 `transferMoney`는 누가 보내든 `ORDER BY user_id … FOR UPDATE`로, `reserveStock`은 상품 ID 순으로 잠근다

2. **Lock timeout 설정**

```sql
-- 트랜잭션 안에서 SET LOCAL로 건다. 그냥 SET은 pool 커넥션에 남아 다음 요청에도 적용된다
BEGIN;
SET LOCAL lock_timeout = '5s';       -- 초과하면 55P03 오류로 롤백
SET LOCAL statement_timeout = '30s';
-- ... 쿼리 ...
COMMIT;
```

3. **NOWAIT / SKIP LOCKED 사용**

```sql
-- 즉시 실패하거나 건너뛰기
SELECT * FROM tasks FOR UPDATE NOWAIT;
SELECT * FROM tasks FOR UPDATE SKIP LOCKED;
```

4. **PostgreSQL deadlock detection**: PostgreSQL은 자동으로 deadlock을 감지하고 한 트랜잭션을 abort함 (기본 1초 `deadlock_timeout`). 중단된 쪽은 `40P01`을 받으므로 트랜잭션 전체를 [재시도](database.md#6-transaction-isolation-levels)한다

## 실무 가이드라인

| 상황                  | 추천 전략                                       |
| ------------------- | ------------------------------------------- |
| 충돌 드문 경우 (일반 CRUD)  | Optimistic locking (version)                |
| 한 행의 잔액·재고 차감      | 조건부 atomic update (`WHERE stock >= n`)      |
| 여러 행을 읽고 판단한 뒤 수정   | Pessimistic locking (SELECT FOR UPDATE)     |
| 단순 증감 연산            | Atomic SQL update (`SET value = value + 1`) |
| 프로세스 간 배타 실행        | Advisory locks 또는 Redis distributed lock    |
| 같은 프로세스 내 async 직렬화 | AsyncMutex                                  |
| 동시 실행 수 제한          | AsyncSemaphore                              |
| Job queue (하나만 처리)  | SELECT FOR UPDATE SKIP LOCKED               |

### 원칙

1. **가능하면 lock을 피하라**: atomic operation으로 충분한 경우가 많다
2. **Lock 범위를 최소화**: 트랜잭션을 짧게, lock 시간을 최소로
3. **Lock 순서를 일관되게**: deadlock 방지의 가장 효과적인 방법
4. **Timeout 항상 설정**: 무한 대기는 서비스 장애로 이어짐
5. **모니터링**: `pg_stat_activity`에서 `wait_event_type = 'Lock'` 확인

---

## Related

- [nodejs-internals.md](nodejs-internals.md) — Event Loop·Worker Threads 내부 동작
- [performance.md](performance.md) — 병목 진단·CPU 프로파일링
- [message-queues.md](message-queues.md) — 비동기 작업 큐·consumer concurrency
- [resilience.md](resilience.md) — 동시성 제어·timeout·graceful shutdown
