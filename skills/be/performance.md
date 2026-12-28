# Performance

## 목차

1. [Node.js 프로파일링](#nodejs-프로파일링)
2. [N+1 쿼리 탐지 & 해결](#n1-쿼리-탐지--해결)
3. [Memory Leak 진단](#memory-leak-진단)
4. [Benchmark 도구](#benchmark-도구)
5. [Database Query Optimization](#database-query-optimization)
6. [Bundle/Startup Optimization](#bundlestartup-optimization)
7. [실무 체크리스트](#실무-체크리스트)

## Node.js 프로파일링

### --inspect (Chrome DevTools)

```bash
# 디버그 모드로 실행 (기본값 127.0.0.1:9229)
node --inspect server.js

# 특정 포트 — host는 항상 127.0.0.1로 둔다
node --inspect=127.0.0.1:9230 server.js

# 시작 시 바로 break
node --inspect-brk server.js
```

> `0.0.0.0`에 바인딩하지 않는다. inspector에는 인증이 없어서 포트에 닿는 누구나 프로세스 안에서 코드를 실행할 수 있다([Node.js 경고](https://nodejs.org/api/cli.html#warning-binding-inspector-to-a-public-ipport-combination-is-insecure)). 원격 서버는 SSH 터널로 붙는다 → [debugging.md](debugging.md#remote-debugging-nodejs---inspect).

Chrome에서 `chrome://inspect` → "Open dedicated DevTools for Node" → Performance/Memory 탭.

### Flame Graph

```bash
# Node.js 내장 CPU 프로파일러: 부하를 준 뒤 프로세스가 정상 종료하면 .cpuprofile이 남는다
node --cpu-prof --cpu-prof-dir=./profiles server.js
# Chrome DevTools Performance 탭에서 파일을 열면 flame chart로 보인다
```

> 실행 중인 프로세스의 프로파일링(인증된 엔드포인트, `perf`)과 외부 도구(0x, clinic)는 [debugging.md](debugging.md#cpu-profiling-flame-graphs)에 정식 정의가 있다.

## N+1 쿼리 탐지 & 해결

### 문제

```typescript
// ❌ N+1: 유저 100명 조회 → 각 유저의 주문을 개별 쿼리
const userRows = await db.query.users.findMany({ limit: 100 });
const result = [];
for (const user of userRows) {
  const orderRows = await db.query.orders.findMany({
    where: eq(orders.userId, user.id), // 100번 실행!
  });
  result.push({ ...user, orders: orderRows });
}
// 총 101개 쿼리
```

> 결과 변수에 테이블과 같은 이름(`orders`)을 쓰지 않는다. `const orders = await …where: eq(orders.userId, …)`는 초기화 전의 자기 자신을 가리켜 ReferenceError가 난다.

### 해결 방법

```typescript
// ✅ 1. JOIN으로 한 번에
const usersWithOrders = await db.query.users.findMany({
  limit: 100,
  with: {
    orders: true, // Drizzle relations 사용
  },
});

// ✅ 2. Batch 조회 (IN clause)
const userRows = await db.query.users.findMany({ limit: 100 });
const userIds = userRows.map(u => u.id);

const orderRows = await db.query.orders.findMany({
  where: inArray(orders.userId, userIds),
});

// userId로 그룹핑
const ordersByUser = Map.groupBy(orderRows, o => o.userId);
const result = userRows.map(u => ({
  ...u,
  orders: ordersByUser.get(u.id) ?? [],
}));
// 총 2개 쿼리

// ✅ 3. DataLoader 패턴 (GraphQL에서 주로 사용)
import DataLoader from 'dataloader';

// 요청마다 새로 만든다. 모듈 전역으로 두면 캐시가 사용자끼리 공유되고 오래된 값이 남는다.
const createOrderLoader = () =>
  new DataLoader(async (userIds: readonly string[]) => {
    const orderRows = await db.query.orders.findMany({
      where: inArray(orders.userId, [...userIds]),
    });
    const byUser = Map.groupBy(orderRows, o => o.userId);
    return userIds.map(id => byUser.get(id) ?? []);
  });

// 같은 tick에 호출된 load()만 합쳐진다. await를 연달아 쓰면 쿼리가 2번 나간다.
const orderLoader = createOrderLoader();
const [orders1, orders2] = await Promise.all([
  orderLoader.load('user-1'),
  orderLoader.load('user-2'),
]);
// → 1개 쿼리로 합쳐짐
```

### N+1 탐지

```typescript
import { AsyncLocalStorage } from 'node:async_hooks';

// 요청별 쿼리 카운터. 모듈 전역 변수로 세면 동시 요청끼리 값이 섞인다.
const queryStats = new AsyncLocalStorage<{ count: number }>();

// Drizzle logger
const db = drizzle(sql, {
  schema,
  logger: {
    logQuery() {
      const stats = queryStats.getStore();
      if (stats) stats.count++;
    },
  },
});

// done을 run() 안에서 불러야 이후 훅과 핸들러가 같은 store를 본다
app.addHook('onRequest', (_request, _reply, done) => queryStats.run({ count: 0 }, done));
app.addHook('onResponse', async (request) => {
  const queryCount = queryStats.getStore()?.count ?? 0;
  if (queryCount > 10) {
    // request.url에는 쿼리스트링이 들어 있으므로 라우트 패턴을 남긴다
    request.log.warn({ queryCount, route: request.routeOptions.url }, 'Possible N+1 query');
  }
});
```

## Memory Leak 진단

### Heapdump

1. `heapUsed`가 GC 뒤에도 계속 오르는지 메트릭으로 확인한다.
2. 트래픽에서 뺀 인스턴스에서 힙 스냅샷을 두 번 뜨고 Comparison 뷰로 늘어난 객체를 찾는다.
3. 임계값을 넘을 때마다 `v8.writeHeapSnapshot()`을 부르는 타이머는 두지 않는다. 동기 작업이라 이벤트 루프가 멈추고, 힙의 약 2배 메모리가 필요해 OOM kill을 앞당긴다.

> 스냅샷을 뜨는 방법(플래그·시그널·인증된 엔드포인트)과 파일 취급은 [debugging.md](debugging.md#memory-leak-추적)에 정식 정의가 있다.

### 흔한 Memory Leak 패턴

```typescript
// ❌ 1. 이벤트 리스너 누적
class Service {
  init() {
    // 매번 호출할 때마다 리스너가 추가됨
    emitter.on('data', this.handleData);
  }
}
// ✅ 정리 필요
class Service {
  init() { emitter.on('data', this.handleData); }
  destroy() { emitter.off('data', this.handleData); }
}

// ❌ 2. 무한히 커지는 Map/Set/Array
const cache = new Map();
function getItem(key) {
  if (!cache.has(key)) {
    cache.set(key, fetchFromDB(key)); // 계속 커짐!
  }
  return cache.get(key);
}
// ✅ LRU Cache 사용
import { LRUCache } from 'lru-cache';
const cache = new LRUCache({ max: 1000 });

// ❌ 3. Closure가 큰 객체 참조 유지
function processLargeData() {
  const hugeArray = new Array(1000000).fill('x');
  const logSize = () => console.log(hugeArray.length); // hugeArray를 캡처
  logSize();
  return () => {
    // 이 함수는 hugeArray를 안 쓰지만, 같은 scope의 logSize가 캡처해서 context가 공유되므로 유지된다
    console.log('done');
  };
}
```

> **V8 메모리 구조·GC 알고리즘(Scavenge/Mark-Sweep/Mark-Compact)·`--max-old-space-size` 옵션** 이론은 [nodejs-internals.md](nodejs-internals.md#memory-management--v8-gc)에 정식 정의가 있다.
>
> 이 절은 **leak 패턴 식별**에 집중한다. 스냅샷을 뜨고 비교하는 절차는 [debugging.md](debugging.md#memory-leak-추적)를 따른다.

## Benchmark 도구

### autocannon (HTTP 벤치마크)

```bash
# 기본 벤치마크
npx autocannon -c 100 -d 30 http://localhost:3000/health/live
# -c: concurrent connections, -d: duration (seconds)

# POST 요청
npx autocannon -c 50 -d 10 -m POST \
  -H "Content-Type: application/json" \
  -b '{"name":"test"}' \
  http://localhost:3000/api/users
```

### k6 (시나리오 기반 부하 테스트)

```javascript
// load-test.js
import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [
    { duration: '30s', target: 20 },   // ramp up
    { duration: '1m', target: 100 },    // peak
    { duration: '30s', target: 0 },     // ramp down
  ],
  thresholds: {
    http_req_duration: ['p(95)<200'],   // 95% < 200ms
    http_req_failed: ['rate<0.01'],     // 에러율 < 1%
  },
};

export default function () {
  const res = http.get('http://localhost:3000/api/products');

  check(res, {
    'status is 200': (r) => r.status === 200,
    'response time < 200ms': (r) => r.timings.duration < 200,
  });

  sleep(1);
}
```

```bash
k6 run load-test.js
```

## Database Query Optimization

### EXPLAIN ANALYZE

```sql
-- 실행 계획 분석 (ANALYZE는 쿼리를 실제로 실행한다. INSERT/UPDATE/DELETE는 BEGIN … ROLLBACK 안에서)
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT o.* FROM orders o
JOIN users u ON u.id = o.user_id
WHERE u.email = 'test@example.com'
AND o.created_at > '2024-01-01';

-- 주요 지표:
-- 큰 테이블에서 적은 행만 읽는데 Seq Scan → 인덱스 검토 (작은 테이블이나 대부분을 읽는 쿼리는 Seq Scan이 정상)
-- actual time: 실제 실행 시간
-- rows: 예상 vs 실제 행 수 (차이가 크면 ANALYZE 필요)
-- Buffers: shared hit(캐시) vs read(디스크)
```

### pg_stat_statements

```sql
-- 활성화 (postgresql.conf, 재시작 필요)
-- shared_preload_libraries = 'pg_stat_statements'
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- 느린 쿼리 top 10
SELECT
  query,
  calls,
  mean_exec_time::numeric(10,2) as avg_ms,
  total_exec_time::numeric(10,2) as total_ms,
  rows
FROM pg_stat_statements
ORDER BY mean_exec_time DESC
LIMIT 10;

-- 총 실행 시간 기준 (가장 영향력 큰 쿼리)
SELECT
  query,
  calls,
  total_exec_time::numeric(10,2) as total_ms,
  (total_exec_time / sum(total_exec_time) OVER() * 100)::numeric(5,2) as pct
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 10;
```

### 인덱스 최적화

```sql
-- 사용하지 않는 인덱스 찾기
-- UNIQUE·PK·EXCLUDE 인덱스는 조회에 안 쓰여도 제약을 지키므로 제외한다
SELECT
  s.schemaname,
  s.relname AS table_name,
  s.indexrelname AS index_name,
  s.idx_scan AS times_used,
  pg_size_pretty(pg_relation_size(s.indexrelid)) AS size
FROM pg_stat_user_indexes s
JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE s.idx_scan = 0
  AND NOT i.indisunique
  AND NOT i.indisexclusion
ORDER BY pg_relation_size(s.indexrelid) DESC;

-- 지우기 전에 확인: 통계가 언제부터 쌓였나 (월말 배치만 쓰는 인덱스일 수 있다)
-- read replica는 통계가 따로 쌓이므로 replica에서도 위 쿼리를 실행한다
SELECT stats_reset FROM pg_stat_database WHERE datname = current_database();

-- 중복 인덱스 찾기: redundant_index의 컬럼이 covered_by의 앞부분과 같다
SELECT
  b.indrelid::regclass AS table_name,
  b.indexrelid::regclass AS redundant_index,
  a.indexrelid::regclass AS covered_by,
  pg_size_pretty(pg_relation_size(b.indexrelid)) AS redundant_size
FROM pg_index b
JOIN pg_index a ON a.indrelid = b.indrelid AND a.indexrelid <> b.indexrelid
JOIN pg_class bc ON bc.oid = b.indexrelid
JOIN pg_class ac ON ac.oid = a.indexrelid
JOIN pg_am am ON am.oid = bc.relam AND am.oid = ac.relam AND am.amname = 'btree'
JOIN pg_stat_user_tables t ON t.relid = b.indrelid
WHERE NOT b.indisunique                          -- 유일성을 지키는 인덱스는 지우지 않는다
  AND a.indisvalid
  AND a.indpred IS NULL AND b.indpred IS NULL    -- 부분 인덱스 제외
  AND a.indexprs IS NULL AND b.indexprs IS NULL  -- 표현식 인덱스 제외
  AND b.indnatts = b.indnkeyatts                 -- INCLUDE 컬럼이 있으면 제외
  AND b.indnkeyatts <= a.indnkeyatts
  -- 끝에 공백을 붙여 컬럼 번호 1과 12를 구분한다
  AND a.indkey::text || ' ' LIKE b.indkey::text || ' %'
  AND a.indclass::text || ' ' LIKE b.indclass::text || ' %'
  AND a.indcollation::text || ' ' LIKE b.indcollation::text || ' %'
  AND a.indoption::text || ' ' LIKE b.indoption::text || ' %'
  -- 완전히 같은 두 인덱스는 하나만 보여 준다
  AND (a.indkey::text <> b.indkey::text OR a.indisunique OR a.indexrelid < b.indexrelid)
ORDER BY pg_relation_size(b.indexrelid) DESC;

-- 삭제는 쓰기를 막지 않게 (트랜잭션 밖에서 실행)
-- DROP INDEX CONCURRENTLY <redundant_index>;

-- 누락된 인덱스 힌트 (sequential scan이 많은 테이블)
SELECT
  relname,
  seq_scan,
  seq_tup_read,
  idx_scan,
  n_live_tup
FROM pg_stat_user_tables
WHERE seq_scan > 100
AND n_live_tup > 10000
ORDER BY seq_tup_read DESC;
```

## Bundle/Startup Optimization

```typescript
// Lazy import로 startup 시간 단축
app.get('/api/reports/pdf', async (request, reply) => {
  // PDF 생성은 드물게 사용 → lazy import
  const { generatePDF } = await import('./modules/reports/pdf-generator.js');
  const pdf = await generatePDF(request.query);
  return reply.type('application/pdf').send(pdf);
});

// Fastify plugin 등록 최적화
// ❌ 모든 플러그인을 동기적으로 로드
// ✅ 라우트별로 필요한 플러그인만 로드
app.register(async (fastify) => {
  // /api/admin/* 라우트에서만 admin 플러그인 로드
  await fastify.register(adminPlugin);
  fastify.get(
    '/api/admin/dashboard',
    { preHandler: [fastify.authenticate, fastify.authorize('admin')] },
    adminHandler,
  );
});
```

## 실무 체크리스트

1. **쿼리 최적화 먼저**: 캐시 추가 전에 쿼리 자체를 최적화
2. **N+1 확인**: 모든 리스트 API에서 쿼리 수 확인
3. **인덱스 검증**: 자주 사용하는 WHERE, JOIN 컬럼에 인덱스
4. **Connection pooling**: DB, Redis 연결 수 적절히 설정
5. **메모리 모니터링**: RSS, heapUsed 추이 확인
6. **벤치마크**: 변경 전후 성능 비교 (autocannon)
7. **Profiling**: 병목은 추측이 아닌 측정으로 찾기

---

## Related

- [debugging.md](debugging.md) — 힙 스냅샷·CPU 프로파일링 절차 (정본)
- [nodejs-internals.md](nodejs-internals.md) — V8 GC·메모리 구조
- [caching.md](caching.md) — 캐시 히트율·응답 속도
- [database.md](database.md) — Query 프로파일링·Connection Pool
- [observability.md](observability.md) — 메트릭 수집·APM
