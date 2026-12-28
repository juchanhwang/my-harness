# Microservices

## 목차

1. [Monolith vs Microservices 결정 기준](#monolith-vs-microservices-결정-기준)
2. [Service Decomposition 전략](#service-decomposition-전략)
3. [API Gateway Pattern](#api-gateway-pattern)
4. [Service Discovery](#service-discovery)
5. [Inter-Service Communication](#inter-service-communication)
6. [Data Ownership & Database per Service](#data-ownership--database-per-service)
7. [Strangler Fig Pattern (점진적 마이그레이션)](#strangler-fig-pattern-점진적-마이그레이션)
8. [실무 가이드라인](#실무-가이드라인)

## Monolith vs Microservices 결정 기준

| 기준      | Monolith 유리 | Microservices 유리 |
| ------- | ----------- | ---------------- |
| 팀 규모    | < 10명       | 10명+ (여러 팀)      |
| 도메인 복잡도 | 단순~중간      | 높음, 경계가 명확       |
| 배포 주기   | 통합 배포 가능    | 독립 배포 필요         |
| 확장 요구   | 균일한 트래픽     | 서비스별 다른 확장       |
| 기술 다양성  | 단일 스택       | 서비스별 최적 기술       |
| 운영 역량   | DevOps 미성숙  | 성숙한 DevOps/SRE   |

> "Monolith first" — 도메인을 충분히 이해한 후 분리하라. 경계를 잘못 잡으면 distributed monolith가 된다.

### Modular Monolith (중간 선택지)

```
src/
├── modules/
│   ├── order/              # 규칙이 많은 모듈만 안에서 계층을 나눈다
│   │   ├── domain/
│   │   ├── application/
│   │   └── infrastructure/
│   ├── payment/            # 나머지는 평평하게 둔다
│   │   ├── payment.service.ts      # 다른 모듈에 여는 것은 이 서비스 하나
│   │   └── payment.repository.ts   # 모듈 안에서만 쓴다
│   └── notification/
├── shared/             # 공통 인프라
└── main.ts
```

- **모듈마다 서비스 하나만 다른 모듈에 연다.** NestJS는 `exports`에 넣은 provider, Fastify는 plugin이 `decorate`한 서비스가 공개 API다. 파일을 모아 다시 내보내는 `index.ts`(barrel)는 만들지 않는다. 한 파일만 필요해도 모듈 전체를 불러와 순환 의존이 생기기 쉽다.
- **다른 모듈의 데이터를 바꿀 때는 그 모듈의 서비스를 부른다.** 조회는 자기 저장소에서 그 테이블을 직접 읽어도 된다 ([architecture.md](architecture.md#기능-사이의-호출)).
- **별도 서비스로 떼어낼 모듈이 정해지면**, 그 모듈의 테이블을 읽던 쿼리도 서비스 호출로 먼저 바꾼다. 테이블 소유까지 나뉘어야 DB를 따로 둘 수 있다.

## Service Decomposition 전략

### By Business Capability

비즈니스 기능 단위로 분리.

```
이커머스:
- Order Service (주문 관리)
- Payment Service (결제 처리)
- Inventory Service (재고 관리)
- Shipping Service (배송 관리)
- Notification Service (알림)
- User Service (사용자 관리)
```

### By Subdomain (DDD)

```
Core Domain      → 직접 구현 (차별화 요소)
Supporting Domain → 직접 또는 오프더셀프
Generic Domain    → 외부 서비스 (인증, 이메일, 결제)
```

### 분리 기준 체크리스트

1. **독립 배포 가능한가?** — 다른 서비스 변경 없이 배포 가능
2. **독립 확장 가능한가?** — 이 서비스만 scale out 가능
3. **데이터 소유권이 명확한가?** — 다른 서비스의 DB를 직접 접근하지 않음
4. **팀 소유권이 가능한가?** — 한 팀이 책임질 수 있는 크기
5. **장애 격리가 되는가?** — 이 서비스 장애가 다른 서비스에 영향 최소

## API Gateway Pattern

클라이언트의 단일 진입점. 라우팅, 인증, rate limiting 등 cross-cutting concern 처리.

```
Client → API Gateway → Order Service
                     → Payment Service
                     → User Service

API Gateway 역할:
- Request routing
- Authentication/Authorization
- Rate limiting
- Request/Response transformation
- Load balancing
- Circuit breaking
- Logging/Monitoring
```

> **Rate limiting 구현**: API Gateway/인프라 레벨은 [system-design.md](system-design.md#reverse-proxy-nginx), 애플리케이션 레벨(`@fastify/rate-limit`, 라우트 단위)은 [security.md](security.md#4-rate-limiting) 참조. 이 문서는 gateway의 역할 나열만 다룬다.

```typescript
// 간단한 API Gateway (Fastify)
import Fastify from 'fastify';
import httpProxy from '@fastify/http-proxy';

const gateway = Fastify();

// 서비스별 라우팅
gateway.register(httpProxy, {
  upstream: 'http://order-service:3001',
  prefix: '/api/orders',
  rewritePrefix: '/orders',
});

gateway.register(httpProxy, {
  upstream: 'http://payment-service:3002',
  prefix: '/api/payments',
  rewritePrefix: '/payments',
});

gateway.register(httpProxy, {
  upstream: 'http://user-service:3003',
  prefix: '/api/users',
  rewritePrefix: '/users',
});

// 공통 미들웨어
gateway.addHook('onRequest', async (request) => {
  // 인증 검증
  await verifyAuth(request);
  // Rate limiting
  await checkRateLimit(request);
});

// Fastify 기본 host는 localhost라서, 지정하지 않으면 컨테이너 밖에서 접속할 수 없다
await gateway.listen({ port: 8080, host: '0.0.0.0' });
```

## Service Discovery

서비스 인스턴스의 위치(IP:port)를 동적으로 찾는 메커니즘.

### Client-Side Discovery

```
Service Registry (Consul, etcd)에 등록
→ 클라이언트가 registry에서 목록 조회
→ 클라이언트가 직접 load balancing
```

### Server-Side Discovery

```
Service Registry에 등록
→ Load Balancer가 registry에서 목록 조회
→ 요청을 적절한 인스턴스로 라우팅
```

### Kubernetes 환경

```yaml
# Kubernetes Service = 내장 service discovery
apiVersion: v1
kind: Service
metadata:
  name: order-service
spec:
  selector:
    app: order-service
  ports:
    - port: 3000
# 다른 서비스에서: http://order-service:3000
```

## Inter-Service Communication

### Sync (동기)

```typescript
// HTTP (REST): timeout과 상태 코드 확인은 필수. fetch는 4xx·5xx에서 reject하지 않는다
const res = await fetch('http://order-service:3001/orders/123', {
  signal: AbortSignal.timeout(3000),
});
if (!res.ok) throw new Error(`order-service responded ${res.status}`);
const order = await res.json();

// gRPC (성능 중요 시): deadline을 준다
const grpcOrder = await orderClient.getOrder({ id: '123' }, { deadline: Date.now() + 3000 });
```

### Async (비동기)

```typescript
// Event-based (이벤트 발행 → 구독자가 처리)
await eventBus.publish('order.created', { orderId: '123', amount: 50000 });

// Message Queue (작업 위임). 결제 금액은 worker가 주문에서 다시 계산한다
await queue.add('process-payment', { orderId: '123' });
```

> DB 변경과 함께 나가야 하는 이벤트는 커밋 뒤에 바로 `publish`하지 않는다. 그 사이에 프로세스가 죽으면 이벤트가 사라진다. 같은 트랜잭션에서 outbox 테이블에 쓰고 relay가 발행한다 → [message-queues.md](message-queues.md#outbox-pattern-transactional-outbox).

### 선택 기준

| 동기          | 비동기             |
| ----------- | --------------- |
| 즉시 응답 필요    | 응답 불필요 또는 지연 가능 |
| 간단한 요청-응답   | 장기 실행 작업        |
| 강한 일관성 필요   | 최종 일관성 허용       |
| 서비스 간 결합도 높음 | 느슨한 결합          |

## Data Ownership & Database per Service

```
핵심 규칙: 각 서비스는 자체 DB를 소유.
다른 서비스의 DB에 직접 접근 금지.

Order Service → orders_db
Payment Service → payments_db
User Service → users_db

데이터가 필요하면:
1. API 호출 (sync)
2. 이벤트 구독으로 로컬 복사본 유지 (async)
```

```typescript
// ❌ 직접 다른 서비스의 DB 접근
const user = await otherServiceDb.query.users.findFirst(...);

// ✅ API 호출
const user = await userServiceClient.getUser(userId);

// ✅ 이벤트로 로컬 복사본 유지
eventBus.subscribe('user.updated', async (event) => {
  const { id, name, email, version } = event.data;
  await db.insert(userProjections).values({ userId: id, name, email, version }).onConflictDoUpdate({
    target: userProjections.userId,
    set: { name, email, version },
    // 이벤트는 중복되거나 순서가 바뀌어 올 수 있다. 더 새로운 version일 때만 덮어쓴다
    setWhere: lt(userProjections.version, version),
  });
});
```

## Strangler Fig Pattern (점진적 마이그레이션)

레거시 모놀리스를 점진적으로 마이크로서비스로 교체.

```
Phase 1: 프록시 설정
┌──────────┐    ┌──────────┐    ┌──────────────┐
│ Client   │───→│ Proxy    │───→│ Monolith     │
└──────────┘    └──────────┘    └──────────────┘

Phase 2: 일부 기능 분리
┌──────────┐    ┌──────────┐    ┌──────────────┐
│ Client   │───→│ Proxy    │─┬─→│ Monolith     │
└──────────┘    └──────────┘ │  └──────────────┘
                              │  ┌──────────────┐
                              └─→│ New Service  │
                                 └──────────────┘

Phase 3: 점점 더 많은 기능 분리
...

Phase N: 모놀리스 제거
```

```typescript
// Proxy에서 feature flag로 트래픽 분배 (@fastify/http-proxy)
import type { FastifyRequest } from 'fastify';

declare module 'fastify' {
  interface FastifyRequest { ordersUpstream: string }
}

const LEGACY_URL = 'http://monolith:3000';
const ORDER_SERVICE_URL = 'http://order-service:3001';
gateway.decorateRequest('ordersUpstream', LEGACY_URL);

await gateway.register(httpProxy, {
  upstream: '', // 요청마다 getUpstream으로 정한다
  prefix: '/api/orders',
  rewritePrefix: '/api/orders', // 새 서비스가 모놀리스와 같은 경로를 그대로 받는다
  preHandler: async (request) => {
    // 사용자 ID를 넘겨야 같은 사용자가 요청마다 다른 쪽으로 가지 않는다
    const useNewService = await featureFlags.isEnabled('orders-microservice', request.user.sub);
    request.ordersUpstream = useNewService ? ORDER_SERVICE_URL : LEGACY_URL;
  },
  replyOptions: {
    getUpstream: (request) => (request as FastifyRequest).ordersUpstream,
  },
});
```

> `onRequest` 훅에서 `http-proxy`의 `proxy.web(request.raw, reply.raw)`를 직접 부르지 않는다. Fastify는 응답이 넘어간 것을 몰라서 라우팅을 계속하고, 업스트림 응답 대신 404가 나간다.

### 마이그레이션 단계

1. **식별**: 분리할 기능 선정 (경계가 명확한 것부터)
2. **인터페이스 정의**: API 계약 작성
3. **구현**: 새 서비스 구현 + 테스트
4. **병행 운영**: 프록시로 트래픽 분배, 양쪽 결과 비교
5. **전환**: 트래픽 100% 새 서비스로
6. **정리**: 모놀리스에서 해당 코드 제거

## 실무 가이드라인

1. **Start with monolith**: 도메인 이해 없이 분리하면 distributed monolith
2. **2 pizza rule**: 서비스 크기는 한 팀(6-8명)이 소유할 수 있는 정도
3. **Database per service**: 절대 DB 공유하지 않기
4. **Async first**: 서비스 간 통신은 가능하면 비동기
5. **Observability 필수**: 분산 추적, 중앙 로깅 없으면 디버깅 불가
6. **Contract testing**: 서비스 간 API 계약을 테스트로 보장
7. **운영 역량 확인**: CI/CD, 모니터링, 로깅이 준비되지 않으면 분리하지 마라

---

## Related

- [distributed-systems.md](distributed-systems.md) — Consensus·멱등성·분산 락
- [message-queues.md](message-queues.md) — Saga·Outbox·Dead Letter Queue
- [system-design.md](system-design.md) — Load Balancer·Reverse Proxy·파티셔닝
- [observability.md](observability.md) — 분산 추적·서비스 간 로깅
- [resilience.md](resilience.md) — 서비스 간 timeout·Circuit Breaker
