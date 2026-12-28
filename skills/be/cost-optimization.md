# Cost Optimization

## 목차

1. [Database 비용 최적화](#database-비용-최적화)
2. [Infrastructure 비용](#infrastructure-비용)
3. [API 호출 최적화](#api-호출-최적화)
4. [Serverless vs Always-On](#serverless-vs-always-on)
5. [Monitoring-Driven Optimization](#monitoring-driven-optimization)
6. [원칙](#원칙)

## Database 비용 최적화

### 쿼리 효율

```sql
-- ❌ 불필요한 데이터 조회
SELECT * FROM orders WHERE user_id = '123';

-- ✅ 필요한 컬럼만
SELECT id, status, total_amount, created_at FROM orders WHERE user_id = '123';

-- ❌ 대량 데이터 풀스캔
SELECT COUNT(*) FROM orders;

-- ✅ 근사치로 충분하면 (마지막 VACUUM·ANALYZE 기준. 한 번도 실행되지 않은 테이블은 -1)
SELECT reltuples::bigint AS estimate FROM pg_class WHERE oid = 'public.orders'::regclass;
```

### Connection 관리

```typescript
// Connection pool 적정 크기 = (코어 수 × 2) + effective_spindle_count
// 예: 4코어 + SSD(1) = 9개
// 과하면: DB 메모리 낭비, 컨텍스트 스위칭
// 부족하면: 요청 대기
// 이 크기는 DB 하나가 받는 총량의 출발점이다. 인스턴스가 여러 대면 나눠 가진다:
//   인스턴스 수 × max < max_connections − 관리용 여유

const sql = postgres({
  max: 10,              // 인스턴스당. 과도하게 크게 잡지 않기
  idle_timeout: 20,     // 유휴 연결 빠르게 해제
  max_lifetime: 1800,   // 30분 후 갱신 (connection leak 방지)
});

// Serverless에서: connection pooler 사용 (PgBouncer, Neon pooler)
// 이유: serverless는 인스턴스마다 새 connection → 빠르게 고갈
```

### 불필요한 인덱스 제거

사용하지 않거나 중복된 인덱스는 쓰기를 느리게 하고 스토리지를 낭비한다. UNIQUE·부분·표현식 인덱스는 겉보기에 안 쓰여도 지우면 안 될 수 있으므로 단순한 조회로 판단하지 않는다.

> **미사용·중복 인덱스를 찾는 SQL과 삭제 전 확인 사항**은 [performance.md](performance.md#인덱스-최적화)에 정식 정의가 있다.

## Infrastructure 비용

### Right-Sizing

```
문제: "혹시 몰라서" 큰 인스턴스를 선택
현실: 평균 CPU 사용률 5%, 메모리 20%

방법:
1. 2주간 메트릭 수집 (CPU, Memory, Network)
2. P95 사용률 기준으로 인스턴스 크기 결정 (CPU와 메모리 중 더 빠듯한 쪽)
3. 피크 대응은 auto-scaling으로

계산: 시간당 단가 × 730시간 × 대수 (같은 리전의 단가끼리 비교한다)

예 (버지니아 us-east-1, Linux 온디맨드, 2026-12 단가):
  Before: t3.xlarge (4 vCPU, 16GB) $0.1664/h × 3 = 약 $364/월
  After:  t3.medium (2 vCPU, 4GB)  $0.0416/h × 2 = 약 $61/월 + auto-scale로 늘어난 시간만큼
  절감: 약 $304/월 (83%)

서울(ap-northeast-2)은 같은 시점에 t3.xlarge $0.208/h, t3.medium $0.052/h로 25% 비싸다.
```

> 이 문서의 가격은 모두 예시다. 결정하기 전에 [AWS 가격 페이지](https://aws.amazon.com/ec2/pricing/on-demand/)에서 쓰는 리전의 현재 가격을 확인하라.

### Reserved vs On-Demand vs Spot

```
On-Demand: 기본 가격 (유연, 비쌈)
Reserved (1년/3년): 최대 72% 할인 (예측 가능한 워크로드. 기간이 길고 선결제가 많을수록 할인이 크다)
Savings Plans: 시간당 최소 사용량 약정 → 최대 72% 할인
Spot: 최대 90% 할인 (언제든 중단 가능, batch 작업에 적합)
※ AWS가 밝히는 상한이다. 실제 할인율은 인스턴스 종류·리전·약정 조건마다 다르므로 현재 가격을 확인하라

전략:
- Baseline 트래픽 → Reserved
- Peak 대응 → On-Demand + Auto-scaling
- Batch/Worker → Spot (중단 허용)
```

## API 호출 최적화

### Batching

```typescript
// ❌ 개별 호출
for (const userId of userIds) {
  await notificationService.send(userId, message);
}

// ✅ 배치 호출
await notificationService.sendBatch(
  userIds.map(id => ({ userId: id, message }))
);

// 외부 API 비용 절감 (Stripe 등)
// 개별 조회 100건 = 100 API calls
// Batch 조회 = 1 API call (list endpoint + filter)
const charges = await stripe.charges.list({
  created: { gte: startTimestamp },
  limit: 100,
});
```

### 불필요한 API 호출 제거

```typescript
// ❌ 매 요청마다 외부 API 호출
app.get('/api/exchange-rate', async () => {
  return fetchExchangeRate(); // 과금
});

// Response 객체가 아니라 파싱한 JSON을 돌려준다.
// Response 본문은 한 번만 읽을 수 있고 Redis에 직렬화되지 않는다.
async function fetchExchangeRate(): Promise<ExchangeRate> {
  const res = await fetch('https://api.exchangerate.example/latest', {
    signal: AbortSignal.timeout(3000),
  });
  if (!res.ok) throw new Error(`Exchange rate API failed: ${res.status}`); // 에러 응답은 캐시하지 않는다
  return (await res.json()) as ExchangeRate;
}

// ✅ 캐싱 (환율은 1시간 정도 캐시 가능)
app.get('/api/exchange-rate', async () => {
  return cache.get('exchange-rate', fetchExchangeRate, { ttl: 3600 }); // 1시간 캐시
});

// 월 API 호출: 100만 → 730 (시간당 1회)
// 비용 절감: 99.9%
```

## Serverless vs Always-On

```
Serverless (Lambda, Vercel Functions):
  비용 = 요청 수 × (요청 단가 + 실행 시간 × 메모리 × GB-초 단가 + 진입점 단가)
  진입점: API Gateway·ALB 등. 짧은 요청에서는 Lambda 자체보다 비쌀 수 있다
  장점: 트래픽 0일 때 비용 0
  단점: Cold start, 실행 시간 제한

Always-On (EC2, Railway, Container):
  비용 = (인스턴스 + 로드 밸런서) × 시간 (트래픽과 거의 무관)
  장점: 일정한 성능, cold start 없음
  단점: 유휴 시에도 비용 발생

판단 기준:
  손익분기 일 요청 수 = Always-On 일 비용 ÷ Serverless 요청당 비용
  고정된 기준선은 없다. 실행 시간·메모리·진입점에 따라 달라지므로 아래처럼 직접 계산한다
  일정한 트래픽 → Always-On
  불규칙/spike → Serverless
```

### 비용 계산 예제

```
시나리오: API 서버, 일 100만 요청(월 3,000만), 평균 응답 200ms, 메모리 128MB
단가: 버지니아 us-east-1, x86, 2026-12. 프리티어·데이터 전송·퍼블릭 IPv4 비용 제외, 한 달 = 720시간

Serverless (AWS Lambda + API Gateway HTTP API):
  요청:     30M × $0.20/1M = $6.0
  컴퓨팅:   30M × 0.2s × 0.125GB = 750,000 GB-초 × $0.0000166667 = $12.5
  진입점:   30M × $1.00/1M = $30.0
  월 합계:  약 $48.5

Always-On (t3.small 1대 + ALB):
  인스턴스: $0.0208/h × 720 = $15.0
  ALB:      $0.0225/h × 720 = $16.2 + LCU $0.008/h × 1 × 720 = $5.8
  월 합계:  약 $37

→ 진입점 비용을 빼면 Lambda가 싸 보이지만($18.5), 넣으면 Always-On이 싸다
→ 이 조건의 손익분기는 일 약 76만 요청 ($37 ÷ 30일 ÷ 요청 100만 건당 $1.62)
→ 일 1,000만 요청이면 Serverless는 약 $485. Always-On도 인스턴스와 LCU가 늘어나므로 다시 계산한다
→ 1대로는 장애·배포 때 끊긴다. 가용성이 필요하면 2대 이상으로 비교한다
```

> 단가 확인: [Lambda](https://aws.amazon.com/lambda/pricing/), [API Gateway](https://aws.amazon.com/api-gateway/pricing/), [ELB](https://aws.amazon.com/elasticloadbalancing/pricing/). 리전과 시점에 따라 바뀌므로 현재 가격을 확인하라(같은 시점 서울의 HTTP API는 $1.23/1M).

## Monitoring-Driven Optimization

### 비용 모니터링 대시보드

```typescript
// 주요 메트릭
const costMetrics = {
  // DB
  dbConnectionsActive: gauge('db_connections_active'),
  dbQueryDuration: histogram('db_query_duration_ms'),
  dbQueryCount: counter('db_queries_total'),

  // 외부 API
  externalApiCalls: counter('external_api_calls_total', ['service']),
  externalApiCost: counter('external_api_cost_usd', ['service']),

  // Cache
  cacheHitRate: gauge('cache_hit_rate'),
  cacheMissRate: gauge('cache_miss_rate'),

  // Infra
  cpuUtilization: gauge('cpu_utilization_percent'),
  memoryUtilization: gauge('memory_utilization_percent'),
};

// 캐시 히트율 모니터링
let hits = 0, misses = 0;
setInterval(() => {
  const total = hits + misses;
  if (total === 0) return; // 요청이 없으면 0%로 오인해 경고하지 않는다
  const rate = hits / total;
  costMetrics.cacheHitRate.set(rate);
  if (rate < 0.8) {
    console.warn(`Cache hit rate low: ${(rate * 100).toFixed(1)}%`);
  }
  hits = 0; misses = 0;
}, 60000);
```

### 비용 최적화 체크리스트

| 영역     | 확인 사항                           | 빈도    |
| ------ | ------------------------------- | ----- |
| DB     | 미사용 인덱스, 느린 쿼리, connection pool | 월 1회  |
| 캐시     | Hit rate > 80%, TTL 적절성         | 주 1회  |
| 외부 API | 호출 횟수, 캐싱 여부                    | 월 1회  |
| 인프라    | CPU/메모리 사용률, right-sizing       | 월 1회  |
| 스토리지   | 로그 보관 기간, 불필요 데이터               | 분기 1회 |

### 실무 사례

```
가정: RDS는 버지니아 us-east-1, Single-AZ 온디맨드, 2026-12 단가 × 730시간 (스토리지 제외).
      Redis와 외부 API 비용은 설명을 위한 값이다.

Before:
  - PostgreSQL RDS db.r6g.xlarge $0.45/h ($329/월)
  - 모든 쿼리 → DB 직접 조회
  - 외부 API 캐싱 없음 ($200/월 API 비용)

After:
  - PostgreSQL RDS db.r6g.large $0.225/h ($164/월) ← 캐시로 부하가 준 것을 측정한 뒤 right-sizing
  - Redis 캐시 추가 ($50/월) → DB 부하 60% 감소
  - 외부 API 캐싱 → 호출 95% 감소 ($10/월)

  총 비용: $529/월 → $224/월 (58% 절감)
```

## 원칙

1. **측정 먼저, 최적화 나중**: 추측으로 최적화하지 마라
2. **큰 것부터**: 가장 비용이 큰 항목부터 최적화
3. **Trade-off 인식**: 비용 절감 vs 성능/안정성
4. **자동화**: 비용 알림, right-sizing 추천 자동화
5. **정기 리뷰**: 월 1회 비용 리뷰 습관화

---

## Related

- [performance.md](performance.md) — 쿼리·인덱스 최적화, 프로파일링
- [caching.md](caching.md) — 캐시로 DB/API 호출 비용 절감
- [deployment.md](deployment.md) — Docker 이미지·플랫폼 배포 설정
- [observability.md](observability.md) — 메트릭 수집
