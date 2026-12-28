# Architecture

## 목차

1. [Layered Architecture 원칙](#1-layered-architecture-원칙)
2. [Service Layer Pattern](#2-service-layer-pattern)
3. [Dependency Injection 원칙](#3-dependency-injection-원칙)
4. [Monorepo 구조 (Turborepo)](#4-monorepo-구조-turborepo)
5. [Event-Driven Architecture (선택적)](#5-event-driven-architecture-선택적)
6. [핵심 원칙 요약](#6-핵심-원칙-요약)

## 1. Layered Architecture 원칙

BE 애플리케이션은 **관심사 분리**를 위한 계층(Layer) 구조로 설계한다. 각 계층은 단방향 의존성(Handler → Service → Repository)을 가지며, 상위 계층이 하위 계층을 호출한다.

### 계층별 책임

```
Handler/Controller Layer — HTTP/transport 관심사 (request parsing, response formatting)
          ↓
Service Layer            — 비즈니스 로직 (validation, orchestration, business rules)
          ↓
Repository Layer         — 데이터 접근 (DB 쿼리, 외부 API 호출)
```

### 원칙

* **단방향 의존성** — 상위가 하위를 알지만, 하위는 상위를 모른다
* **계층 경계 존중** — Handler에서 Repository를 직접 호출하지 않는다
* **Framework 의존성 격리** — Service/Repository는 HTTP framework(Fastify, NestJS 등)에 의존하지 않도록 작성한다

> **Fastify Plugin 기반 아키텍처**(plugin encapsulation, fastify-plugin, plugin 등록 순서)는 [fastify/architecture.md](fastify/architecture.md)에 정식 정의가 있다.
> 이 파일은 framework 중립 아키텍처 원칙에 집중한다.

## 2. Service Layer Pattern

Route handler → Service → Repository 3계층 구조.

### 왜 3계층인가

* **Route handler**: HTTP 관심사 (request parsing, response formatting)
* **Service**: 비즈니스 로직 (validation, orchestration, business rules)
* **Repository**: 데이터 접근 (DB 쿼리, 캐시)

### Service 계층 예제 (framework-agnostic)

```typescript
// services/order.service.ts — 비즈니스 로직 (Fastify 의존성 없음)
export class OrderService {
  constructor(
    private readonly orderRepo: OrderRepository,
    private readonly productRepo: ProductRepository,
  ) {}

  async create(userId: number, items: OrderItemInput[]) {
    // 1. 상품 조회 — 가격은 클라이언트가 아니라 DB 값을 쓴다
    const products = await this.productRepo.findByIds(items.map((i) => i.productId));
    const priceById = new Map(products.map((p) => [p.id, p.price]));

    // 2. 주문 행과 총 금액 계산
    const lines = items.map(({ productId, quantity }): OrderLine => {
      const unitPrice = priceById.get(productId);
      if (unitPrice === undefined) throw new NotFoundError('Product', productId);
      return { productId, quantity, unitPrice };
    });
    const totalAmount = lines.reduce((sum, l) => sum + l.unitPrice * l.quantity, 0);

    // 3. 재고 차감 + 주문 생성 (한 트랜잭션)
    return this.orderRepo.createWithItems(userId, lines, totalAmount);
  }

  async findOwned(orderId: number, userId: number) {
    const order = await this.orderRepo.findByIdForUser(orderId, userId);
    if (!order) throw new NotFoundError('Order', orderId);
    return order;
  }
}
```

### Repository 계층 예제 (framework-agnostic)

```typescript
// repositories/order.repository.ts — 데이터 접근만 (HTTP framework 의존성 없음)
export class OrderRepository {
  constructor(private readonly db: DrizzleDB) {}

  async createWithItems(userId: number, lines: OrderLine[], totalAmount: number) {
    return this.db.transaction(async (tx) => {
      // 재고 확인과 차감을 UPDATE 하나로 한다. 먼저 읽고 나중에 빼면 동시 주문이 재고를 넘긴다.
      // 상품 ID 순으로 잠가 두 주문이 서로를 기다리는 데드락을 피한다
      for (const line of lines.toSorted((a, b) => a.productId - b.productId)) {
        const updated = await tx.update(products)
          .set({ stock: sql`${products.stock} - ${line.quantity}` })
          .where(and(eq(products.id, line.productId), gte(products.stock, line.quantity)))
          .returning({ id: products.id });
        if (updated.length === 0) throw new InsufficientStockError(line.productId); // 전체 롤백
      }

      const [order] = await tx.insert(orders).values({ userId, totalAmount }).returning();
      if (!order) throw new Error('Order insert returned no row');
      await tx.insert(orderItems).values(lines.map((line) => ({ ...line, orderId: order.id })));

      // 후속 작업(이메일 등)은 같은 트랜잭션에 이벤트로 남긴다. 발행은 outbox relay가 한다
      await tx.insert(outboxEvents).values({
        aggregateType: 'Order',
        aggregateId: String(order.id),
        eventType: 'order.created',
        payload: { orderId: order.id, userId, totalAmount },
      });
      return order;
    });
  }

  // 소유자 조건을 쿼리에 넣는다. 조회한 뒤 비교하면 빠뜨린 경로가 생긴다
  async findByIdForUser(id: number, userId: number) {
    const [order] = await this.db.select().from(orders)
      .where(and(eq(orders.id, id), eq(orders.userId, userId)));
    return order;
  }

  async findByUserId(userId: number, pagination: PaginationParams) {
    return this.db.select().from(orders)
      .where(eq(orders.userId, userId))
      .orderBy(desc(orders.createdAt))
      .limit(pagination.limit)
      .offset(pagination.offset);
  }
}
```

핵심: **Service/Repository는 HTTP framework(Fastify, NestJS)에 의존하지 않는다**. framework를 교체해도 비즈니스 로직은 그대로 유지된다.

결제 같은 외부 호출은 이 트랜잭션 안에 넣지 않는다. 응답을 기다리는 동안 재고 행이 잠겨 다른 주문이 모두 멈춘다. outbox의 테이블과 relay는 [message-queues.md](message-queues.md)에 정식 정의가 있다.

## 3. Dependency Injection 원칙

BE 애플리케이션에서 DI는 다음 목적을 달성한다:

* **테스트 가능성** — 의존성을 Mock으로 교체 가능
* **결합도 완화** — 구체 클래스가 아닌 인터페이스에 의존
* **생명주기 관리** — singleton vs request-scoped 등

### DI 구현 방식 비교

| 방식 | 예시 | 특징 |
|------|------|------|
| **Constructor Injection** | `new OrderService(orderRepo, productRepo)` | 명시적, 테스트 용이 |
| **Decorator (Fastify)** | `fastify.decorate('orderService', ...)` | Fastify 인스턴스에 바인딩 |
| **DI Container (NestJS)** | `@Injectable()` + Module system | 자동 resolve, metadata 기반 |

> **Fastify Decorator 기반 DI**(`fastify.decorate`, `declare module 'fastify'`, 서비스 주입 패턴)는 [fastify/architecture.md](fastify/architecture.md#dependency-injection-via-decorators)에 정식 정의가 있다.
> 이 파일은 framework 중립 DI 원칙에 집중한다.

## 4. Monorepo 구조 (Turborepo)

```
project-root/
├── apps/
│   ├── web/              # Next.js 프론트엔드
│   │   ├── src/
│   │   └── package.json
│   └── server/           # 백엔드 애플리케이션
│       └── src/          # framework별 구조는 해당 framework 문서 참조
├── packages/
│   ├── db/               # Drizzle 스키마 & migration (공유)
│   │   ├── src/
│   │   │   ├── schema/
│   │   │   └── index.ts
│   │   ├── drizzle/      # migration SQL files
│   │   └── drizzle.config.ts
│   ├── shared/           # FE-BE 공유 타입, 상수
│   │   ├── src/
│   │   │   ├── types/
│   │   │   └── constants/
│   │   └── package.json
│   └── config/           # ESLint, TypeScript config
│       ├── eslint/
│       └── tsconfig/
├── turbo.json
├── package.json
└── docker-compose.yml
```

> **Fastify 기반 server 앱 디렉토리 구조**(plugins/, routes/, services/, repositories/, errors/)는 [fastify/architecture.md](fastify/architecture.md#디렉토리-구조)에 정식 정의가 있다.

### Turborepo 설정

```jsonc
// turbo.json
{
  "tasks": {
    "build": {
      "dependsOn": ["^build"],
      "outputs": ["dist/**"]
    },
    "dev": {
      "dependsOn": ["^build"],
      "cache": false,
      "persistent": true
    },
    "test": {
      "dependsOn": ["^build"],
      "env": ["TEST_DATABASE_URL"]
    },
    "db:generate": {
      "cache": false
    },
    "db:migrate": {
      "cache": false,
      "env": ["DATABASE_URL"]
    },
    "typecheck": {
      "dependsOn": ["^build"]
    }
  }
}
```

Turborepo 2의 기본값인 [Strict Mode](https://turborepo.dev/docs/crafting-your-repository/using-environment-variables)는 `env`에 적지 않은 변수를 태스크에 넘기지 않는다. 빌드·실행에 쓰는 변수가 있으면 그 태스크에도 적는다.

## 5. Event-Driven Architecture (선택적)

서비스 간 결합도를 낮추기 위해 이벤트 기반 통신:

```typescript
// events/emitter.ts
import { EventEmitter } from 'node:events';

type AppEvents = {
  'order.created': [{ orderId: number; userId: number; amount: number }];
  'order.completed': [{ orderId: number }];
  'user.registered': [{ userId: number; email: string }];
};

export const appEvents = new EventEmitter<AppEvents>();

// 사용: 통계 업데이트처럼 유실돼도 되는 일
appEvents.on('order.created', async ({ orderId, userId, amount }) => {
  // 리스너 안에서 catch한다. emit은 Promise를 기다리지 않아 여기서 throw하면
  // unhandledRejection이 되고, Node 기본값에서는 프로세스가 죽는다
  try {
    await analyticsService.trackPurchase(userId, amount);
  } catch (err) {
    logger.error({ err, orderId }, 'order.created listener failed');
  }
});

// Service에서 이벤트 발행 (커밋된 뒤)
appEvents.emit('order.created', { orderId: order.id, userId, amount: order.totalAmount });
```

메모리 이벤트는 배포나 장애로 프로세스가 끝나면 사라진다. 주문 확인 메일처럼 **유실되면 안 되는 일**은 위 `createWithItems`처럼 `outbox_events`에 함께 저장해 처리한다.

**규모가 커지면**: In-process EventEmitter → BullMQ (Redis-based job queue) → Kafka/RabbitMQ

## 6. 핵심 원칙 요약

1. **Layered architecture** — Handler(HTTP) → Service(비즈니스) → Repository(데이터)
2. **Framework 의존성 격리** — Service/Repository는 HTTP framework 없이 작성
3. **명시적 DI** — 생성자 주입 또는 framework decorator/container
4. **Monorepo로 코드 공유** — DB 스키마, 타입, 상수를 FE-BE 간 공유
5. **이벤트로 결합도 낮추기** — 부가 기능(이메일, 통계)은 이벤트로 분리. 유실되면 안 되면 outbox

---

## Related

- [fastify/architecture.md](fastify/architecture.md) — Fastify plugin 시스템, decorator DI, 디렉토리 구조
- [api-design.md](api-design.md) — REST 원칙, HTTP 컨벤션
- [domain-driven-design.md](domain-driven-design.md) — Aggregate·Bounded Context·레이어 분리
- [system-design.md](system-design.md) — 상위 시스템 구조·컴포넌트 배치
- [deployment.md](deployment.md) — 빌드·배포·환경 분리


