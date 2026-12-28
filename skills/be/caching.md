# Caching

## 목차

1. [Redis 캐싱 패턴](#redis-캐싱-패턴)
2. [Cache Invalidation 전략](#cache-invalidation-전략)
3. [Cache Stampede 방지](#cache-stampede-방지)
4. [Multi-Level Caching](#multi-level-caching)
5. [HTTP Caching](#http-caching)
6. [실무 가이드라인](#실무-가이드라인)

## Redis 캐싱 패턴

### Cache-Aside (Lazy Loading)

가장 일반적인 패턴. 애플리케이션이 캐시를 직접 관리.

```typescript
import { Redis } from 'ioredis';

const redis = new Redis();

class CacheAside<T> {
  constructor(
    private readonly prefix: string,
    private readonly ttlSeconds: number = 300
  ) {}

  async get(key: string, fetcher: () => Promise<T | undefined>): Promise<T | undefined> {
    const cacheKey = `${this.prefix}:${key}`;

    // 1. 캐시 확인
    const cached = await redis.get(cacheKey);
    if (cached) {
      return JSON.parse(cached);
    }

    // 2. 캐시 미스 → DB에서 조회
    const data = await fetcher();

    // 3. 캐시에 저장
    if (data !== null && data !== undefined) {
      await redis.setex(cacheKey, this.ttlSeconds, JSON.stringify(data));
    }

    return data;
  }

  async invalidate(key: string): Promise<void> {
    await redis.del(`${this.prefix}:${key}`);
  }

  async invalidatePattern(pattern: string): Promise<void> {
    // KEYS는 전체 키를 훑는 동안 Redis를 멈춘다 → SCAN으로 나눠 찾는다
    const stream = redis.scanStream({ match: `${this.prefix}:${pattern}`, count: 500 });
    for await (const keys of stream as AsyncIterable<string[]>) {
      if (keys.length > 0) await redis.unlink(...keys);
    }
  }
}

// 사용 — 필요한 컬럼만 캐싱한다. passwordHash 같은 비밀값은 넣지 않고, Date는 JSON을 거치면 문자열이 된다
const userCache = new CacheAside<PublicUser>('user', 600);

async function getUser(userId: string): Promise<PublicUser> {
  const user = await userCache.get(userId, async () => {
    const [row] = await db
      .select({ id: users.id, name: users.name, email: users.email })
      .from(users)
      .where(eq(users.id, userId));
    return row;
  });
  if (!user) throw new NotFoundError('User', userId);
  return user;
}

async function updateUser(userId: string, data: UpdateUserInput) {
  await db.update(users).set(data).where(eq(users.id, userId));
  await userCache.invalidate(userId); // 캐시 무효화
}
```

### Write-Through

쓰기 시 DB에 이어 캐시도 업데이트. 쓴 직후의 읽기가 캐시에서 나온다.

```typescript
class WriteThrough<T> {
  constructor(
    private readonly prefix: string,
    private readonly ttlSeconds: number = 300
  ) {}

  async set(key: string, data: T, dbWriter: (data: T) => Promise<void>): Promise<void> {
    // DB가 먼저다. 둘은 원자적이지 않으므로 캐시 쓰기가 실패하면 TTL까지 옛 값이 남는다
    await dbWriter(data);
    await redis.setex(`${this.prefix}:${key}`, this.ttlSeconds, JSON.stringify(data));
  }

  async get(key: string): Promise<T | null> {
    const cached = await redis.get(`${this.prefix}:${key}`);
    return cached ? JSON.parse(cached) : null;
  }
}
```

### Write-Behind (Write-Back)

캐시에 먼저 쓰고, 나중에 비동기로 DB에 반영. 쓰기 성능 최적화.

```typescript
class WriteBehind {
  async increment(key: string, field: string, value: number = 1): Promise<void> {
    // Redis에 즉시 반영
    await redis.hincrby(`counter:${key}`, field, value);

    // 비동기 DB 동기화 — 5초 동안 들어온 증가분을 한 번에 반영
    await syncQueue.add(
      'sync-counter',
      { key, field },
      {
        delay: 5000,
        attempts: 5,
        // 대기 중이면 새로 등록하지 않고, 실행 중이면 끝난 뒤 한 번 더 실행한다.
        // jobId로 막으면 실행 중이거나 완료된 job이 남아 있을 때 새 요청이 버려진다
        deduplication: { id: `sync-${key}-${field}`, keepLastIfActive: true },
        removeOnComplete: true,
        removeOnFail: { age: 86_400 },
      }
    );
  }
}

// 증가분이 아니라 현재 값을 저장한다 → 재시도해도 결과가 같다
const syncWorker = new Worker('counter-sync', async (job) => {
  const { key, field } = job.data;
  const value = await redis.hget(`counter:${key}`, field);
  if (value === null) return;

  await db.insert(counters)
    .values({ key, field, value: Number(value) })
    .onConflictDoUpdate({
      target: [counters.key, counters.field],
      // Redis 값이 사라져 0부터 다시 세더라도 DB 값이 줄지 않게 한다
      set: { value: sql`GREATEST(${counters.value}, excluded.value)` },
    });
}, { connection });
syncWorker.on('error', (err) => console.error('Worker error:', err.message));

// 조회수, 좋아요 등 높은 쓰기 빈도에 적합
const viewCounter = new WriteBehind();
await viewCounter.increment('post:123', 'views');
```

> DB에 반영되기 전까지 원본은 Redis에만 있다. eviction이 있는 캐시용 인스턴스가 아니라 `noeviction` + AOF 인스턴스에 둔다.

## Cache Invalidation 전략

### 1. Time-based (TTL)

가장 단순. TTL 만료 시 자동 무효화.

```typescript
await redis.setex('user:123', 300, JSON.stringify(data)); // 5분 TTL
```

### 2. Event-based

데이터 변경 시 명시적으로 캐시 무효화.

```typescript
// 사용자 정보 업데이트 시
async function updateUserProfile(userId: string, data: ProfileUpdate) {
  await db.update(users).set(data).where(eq(users.id, userId));

  // 관련된 모든 캐시 무효화
  await Promise.all([
    redis.del(`user:${userId}`),
    redis.del(`user:${userId}:profile`),
    redis.del(`user:${userId}:settings`),
  ]);
}
```

### 3. Version-based

캐시 키에 버전을 포함. 데이터 변경 시 버전만 올리면 이전 캐시는 자동 만료.

```typescript
async function getUserWithVersion(userId: string): Promise<PublicUser> {
  // 첫 INCR의 결과가 1이므로 기본값은 0이어야 한다. '1'이면 첫 무효화가 효과가 없다
  const version = (await redis.get(`user:${userId}:version`)) ?? '0';
  const cacheKey = `user:${userId}:v${version}`;

  const cached = await redis.get(cacheKey);
  if (cached) return JSON.parse(cached);

  const user = await findPublicUser(userId); // 없으면 NotFoundError
  await redis.setex(cacheKey, 3600, JSON.stringify(user));
  return user;
}

async function invalidateUserCache(userId: string) {
  await redis.incr(`user:${userId}:version`);
}
```

## Cache Stampede 방지

캐시 만료 직후 다수의 요청이 동시에 DB를 때리는 문제.

### Mutex Lock (Single Flight)

```typescript
// 토큰을 비교해 자기 락만 푸는 DistributedLock — distributed-systems.md 「Distributed Locks」
const lock = new DistributedLock();

// 값이 없으면 fetcher는 undefined 대신 null을 돌려준다 (undefined는 JSON으로 저장할 수 없다)
async function getWithMutex<T>(
  key: string,
  ttl: number,
  fetcher: () => Promise<T>
): Promise<T> {
  const deadline = Date.now() + 3000; // 대기 상한

  while (Date.now() < deadline) {
    const cached = await redis.get(key);
    if (cached !== null) return JSON.parse(cached);

    const token = await lock.acquire(key, 10_000);
    if (token) {
      try {
        const data = await fetcher();
        await redis.setex(key, ttl, JSON.stringify(data));
        return data;
      } finally {
        await lock.release(key, token);
      }
    }
    // Lock 획득 실패 → 잠시 대기 후 재시도
    await new Promise((r) => setTimeout(r, 100));
  }

  return fetcher(); // 상한을 넘으면 캐시 없이 조회한다
}
```

### Stale-While-Revalidate

만료된 캐시를 일단 반환하고, 백그라운드에서 갱신.

```typescript
async function getWithSWR<T>(
  key: string,
  ttl: number,
  staleTtl: number, // stale 데이터 허용 시간
  fetcher: () => Promise<T>
): Promise<T> {
  const result = await redis.hgetall(key);

  if (result.data) {
    const data = JSON.parse(result.data);
    const expiresAt = parseInt(result.expiresAt);

    if (Date.now() > expiresAt) {
      // 만료됨 → 백그라운드에서 갱신, stale 데이터 반환
      refreshInBackground(key, ttl, staleTtl, fetcher).catch((err) => {
        console.error('Cache refresh failed:', err); // 잡지 않으면 unhandled rejection으로 프로세스가 죽는다
      });
    }

    return data;
  }

  // 캐시 없음 → 동기적으로 가져옴
  const fresh = await fetcher();
  await setWithSWR(key, fresh, ttl, staleTtl);
  return fresh;
}

async function refreshInBackground<T>(
  key: string,
  ttl: number,
  staleTtl: number,
  fetcher: () => Promise<T>
) {
  // 한 요청만 갱신한다. 락을 풀지 않으므로 실패해도 10초에 한 번만 다시 시도한다
  if (!(await lock.acquire(`refresh:${key}`, 10_000))) return;
  await setWithSWR(key, await fetcher(), ttl, staleTtl);
}

async function setWithSWR<T>(key: string, data: T, ttl: number, staleTtl: number) {
  await redis
    .multi() // 사이에 죽어도 만료 없는 키가 남지 않게 한다
    .hset(key, {
      data: JSON.stringify(data),
      expiresAt: (Date.now() + ttl * 1000).toString(),
    })
    .expire(key, ttl + staleTtl) // stale 기간 포함한 전체 TTL
    .exec();
}
```

## Multi-Level Caching

### L1: In-Memory (프로세스 내) + L2: Redis

```typescript
import { LRUCache } from 'lru-cache';

class MultiLevelCache<T extends {}> {
  private l1: LRUCache<string, T>;

  constructor(
    private readonly prefix: string,
    private readonly l2TtlSeconds: number = 300,
    l1Options: { max: number; ttlMs: number } = { max: 1000, ttlMs: 30000 }
  ) {
    this.l1 = new LRUCache<string, T>({
      max: l1Options.max,
      ttl: l1Options.ttlMs,
    });
  }

  async get(key: string, fetcher: () => Promise<T | undefined>): Promise<T | undefined> {
    const fullKey = `${this.prefix}:${key}`;

    // L1 확인
    const l1Hit = this.l1.get(fullKey);
    if (l1Hit !== undefined) return l1Hit;

    // L2 확인
    const l2Hit = await redis.get(fullKey);
    if (l2Hit) {
      const data = JSON.parse(l2Hit) as T;
      this.l1.set(fullKey, data); // L1에 채우기
      return data;
    }

    // DB에서 조회
    const data = await fetcher();
    if (data === undefined) return undefined;
    this.l1.set(fullKey, data);
    await redis.setex(fullKey, this.l2TtlSeconds, JSON.stringify(data));

    return data;
  }

  // L1은 이 프로세스에서만 지워진다. 다른 인스턴스는 L1 TTL까지 옛 값을 쓴다.
  // 그 시간이 문제면 L1 TTL을 줄이거나 Redis Pub/Sub으로 무효화를 알린다
  async invalidate(key: string): Promise<void> {
    const fullKey = `${this.prefix}:${key}`;
    this.l1.delete(fullKey);
    await redis.del(fullKey);
  }
}

// 사용
const configCache = new MultiLevelCache<AppConfig>('config', 600, {
  max: 100,
  ttlMs: 60000,  // L1: 1분, L2: 10분
});

const config = await configCache.get('global', () =>
  db.query.appConfigs.findFirst({ where: eq(appConfigs.key, 'global') })
);
```

## HTTP Caching

### ETag

```typescript
import { createHash } from 'crypto';

app.get<{ Params: { id: string } }>('/api/products/:id', async (request, reply) => {
  const product = await getProduct(request.params.id); // 없으면 NotFoundError
  const etag = `"${createHash('sha256').update(JSON.stringify(product)).digest('hex')}"`;

  // 304에도 같은 헤더를 보낸다
  reply
    .header('ETag', etag)
    .header('Cache-Control', 'private, max-age=0, must-revalidate');

  // 클라이언트가 보낸 ETag과 비교
  if (request.headers['if-none-match'] === etag) {
    return reply.status(304).send(); // Not Modified
  }
  return reply.send(product);
});
```

### Cache-Control

```typescript
// 정적 데이터 — 오래 캐싱
app.get('/api/countries', async (request, reply) => {
  const countries = await getCountries();
  return reply
    .header('Cache-Control', 'public, max-age=86400, s-maxage=86400') // 24h
    .send(countries);
});

// 사용자별 데이터 — 캐싱 제한 (public이면 CDN이 남의 응답을 돌려줄 수 있다)
app.get('/api/me/profile', { preHandler: [app.authenticate] }, async (request, reply) => {
  const profile = await getProfile(request.user.sub);
  return reply
    .header('Cache-Control', 'private, max-age=60') // 1분
    .send(profile);
});

// 민감 데이터 — 캐싱 금지
app.get('/api/me/payment-methods', { preHandler: [app.authenticate] }, async (request, reply) => {
  const methods = await getPaymentMethods(request.user.sub);
  return reply
    .header('Cache-Control', 'no-store')
    .send(methods);
});
```

## 실무 가이드라인

| 데이터 특성      | 캐싱 전략                            | TTL                       |
| ----------- | -------------------------------- | ------------------------- |
| 자주 안 바뀌는 설정 | Cache-aside + 긴 TTL              | 1시간~24시간                 |
| 사용자 프로필     | Cache-aside + event invalidation | 5~10분                    |
| 피드/리스트      | SWR 패턴                           | 1~5분                     |
| 카운터 (조회수 등) | Write-behind                     | 실시간 Redis, 5~30초 DB sync |
| 세션 데이터      | Redis 직접 저장                      | 세션 수명                     |

### 주의사항

1. **Cache invalidation is hard**: 의심스러우면 TTL을 짧게 잡아라
2. **Thundering herd**: 인기 키는 mutex lock 또는 SWR 패턴 사용
3. **Serialization 비용**: 큰 객체는 캐싱 전에 필요한 필드만 추출
4. **메모리 관리**: L1 캐시는 반드시 LRU + max size 제한
5. **모니터링**: hit rate, miss rate, eviction rate 추적
6. **캐시와 BullMQ는 다른 Redis 인스턴스**: 캐시는 `maxmemory` + `allkeys-lru`(또는 `allkeys-lfu`), 큐는 `noeviction`이 필요하다 ([message-queues.md](message-queues.md#운영-필수-설정))

---

## Related

- [database.md](database.md) — Transaction·Isolation (캐시 무효화와 일관성)
- [performance.md](performance.md) — 캐시 히트율·메모리 사용량 프로파일링
- [distributed-systems.md](distributed-systems.md) — 분산 캐시·Idempotency
- [postgresql.md](postgresql.md) — Query 결과 캐싱 대상
