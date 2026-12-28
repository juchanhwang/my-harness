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

### 기능별 폴더

폴더는 **기능(업무)으로 먼저** 나누고, 계층은 그 기능 폴더 안에서 파일로 나눈다. 기능 하나를 바꾸는 커밋이 폴더 하나에 모이게 하려는 것이다.

```
src/modules/
├── orders/
│   ├── order.service.ts        # 일의 순서와 트랜잭션
│   ├── order.rules.ts          # 업무 규칙 (순수 함수) — 규칙이 생겼을 때
│   ├── order.rules.test.ts
│   └── order.repository.ts     # 쿼리
└── products/
    ├── product.service.ts
    └── product.repository.ts
```

* **`src/services/`, `src/repositories/`, `src/domain/`처럼 역할로 나눈 최상위 폴더를 만들지 않는다.** 기능 하나를 바꿀 때마다 모든 폴더를 열게 된다
* **평평하게 시작한다.** 파일이 많아져 찾기 어려운 기능만 그 폴더 안에서 하위 폴더로 나눈다
* **빈 파일을 미리 만들지 않는다.** 규칙이 없으면 `rules.ts`도 없다. 언제 만드는지는 [code-quality.md](code-quality.md#2-구조를-언제-올릴까)에 있다
* **이미 있는 프로젝트는 그 프로젝트의 구조를 따른다.** 역할별 구조라도 새 기능만 다르게 두지 않는다

입구 파일(Fastify route plugin, NestJS controller·module)의 이름과 전역 코드의 위치는 [fastify/architecture.md](fastify/architecture.md#디렉토리-구조)와 [nestjs/architecture.md](nestjs/architecture.md)에 있다.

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
* **계층 경계 존중** — Handler에 쿼리나 업무 규칙을 쓰지 않는다. 규칙이 없는 단순 조회라면 Handler가 Repository를 바로 불러도 된다. 인자를 그대로 넘기기만 하는 Service 메서드는 만들지 않는다
* **기능 경계 존중** — 다른 기능의 데이터를 바꿀 때는 그 기능의 Service를 부른다 ([기능 사이의 호출](#기능-사이의-호출))
* **Framework 의존성 격리** — Service/Repository는 HTTP framework(Fastify, NestJS 등)에 의존하지 않도록 작성한다

> **Fastify Plugin 기반 아키텍처**(plugin encapsulation, fastify-plugin, plugin 등록 순서)는 [fastify/architecture.md](fastify/architecture.md)에 정식 정의가 있다.
> 이 파일은 framework 중립 아키텍처 원칙에 집중한다.

## 2. Service Layer Pattern

Route handler → Service → Repository 3계층 구조.

### 왜 3계층인가

* **Route handler**: HTTP 관심사 (request parsing, response formatting)
* **Service**: 비즈니스 로직 (validation, orchestration, business rules). 계산과 판단이 생기면 DB를 모르는 순수 함수(`*.rules.ts`)로 빼고, Service에는 일의 순서와 트랜잭션을 남긴다
* **Repository**: 데이터 접근 (DB 쿼리, 캐시)

### 업무 규칙 예제

```typescript
// modules/orders/order.rules.ts — 업무 규칙. DB도 HTTP도 모르므로 테스트에 대역이 필요 없다
export interface OrderItemInput { productId: number; quantity: number }
export interface OrderLine extends OrderItemInput { unitPrice: number }

// 가격은 클라이언트가 보낸 값이 아니라 DB의 상품 가격으로 정한다
export function priceOrder(items: OrderItemInput[], prices: Map<number, number>) {
  const lines = items.map(({ productId, quantity }): OrderLine => {
    const unitPrice = prices.get(productId);
    if (unitPrice === undefined) throw new NotFoundError('Product', productId);
    return { productId, quantity, unitPrice };
  });
  const totalAmount = lines.reduce((sum, line) => sum + line.unitPrice * line.quantity, 0);
  return { lines, totalAmount };
}
```

이 함수는 입력과 결과만 있으므로 [DB도 mock도 없이 테스트한다](testing.md#2-unit-testing-vitest).

### Service 계층 예제 (framework-agnostic)

```typescript
// modules/orders/order.service.ts — 일의 순서와 트랜잭션 (Fastify 의존성 없음)
export class OrderService {
  constructor(
    private readonly db: DrizzleDB,
    private readonly orderRepo: OrderRepository,
    private readonly productService: ProductService,
  ) {}

  async create(userId: number, items: OrderItemInput[]) {
    const prices = await this.productService.getPrices(items.map((item) => item.productId));
    const { lines, totalAmount } = priceOrder(items, prices);

    // 재고 차감과 주문 생성은 함께 성공하거나 함께 취소된다
    return this.db.transaction(async (tx) => {
      await this.productService.decreaseStock(lines, tx); // 재고는 상품 기능만 바꾼다
      return this.orderRepo.create({ userId, lines, totalAmount }, tx);
    });
  }

  async findOwned(orderId: number, userId: number) {
    const order = await this.orderRepo.findByIdForUser(orderId, userId);
    if (!order) throw new NotFoundError('Order', orderId);
    return order;
  }
}
```

```typescript
// modules/products/product.service.ts — 상품 데이터를 바꾸는 코드는 이 기능에만 둔다
export class ProductService {
  constructor(private readonly productRepo: ProductRepository) {}

  async getPrices(productIds: number[]) {
    const products = await this.productRepo.findByIds(productIds);
    return new Map(products.map((product) => [product.id, product.price]));
  }

  // 상품 ID 순으로 잠가 두 주문이 서로를 기다리는 데드락을 피한다.
  // 하나라도 부족하면 던져서 부르는 쪽의 트랜잭션 전체를 취소한다
  async decreaseStock(lines: { productId: number; quantity: number }[], tx: Tx) {
    for (const { productId, quantity } of lines.toSorted((a, b) => a.productId - b.productId)) {
      const decreased = await this.productRepo.decreaseStock(productId, quantity, tx);
      if (!decreased) throw new InsufficientStockError(productId);
    }
  }
}
```

### Repository 계층 예제 (framework-agnostic)

```typescript
// modules/orders/order.repository.ts — 데이터 접근만 (HTTP framework 의존성 없음)
interface NewOrder { userId: number; lines: OrderLine[]; totalAmount: number }
interface PaginationParams { limit: number; offset: number }

export class OrderRepository {
  constructor(private readonly db: DrizzleDB) {}

  // 주문·주문 상품·이벤트를 함께 저장한다. 트랜잭션은 부르는 쪽(OrderService)이 연다
  async create({ userId, lines, totalAmount }: NewOrder, tx: Tx) {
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

```typescript
// modules/products/product.repository.ts
export class ProductRepository {
  constructor(private readonly db: DrizzleDB) {}

  async findByIds(ids: number[]) {
    return this.db.select().from(products).where(inArray(products.id, ids));
  }

  // 재고 확인과 차감을 UPDATE 하나로 한다. 먼저 읽고 나중에 빼면 동시 주문이 재고를 넘긴다
  async decreaseStock(id: number, quantity: number, tx: Tx) {
    const updated = await tx.update(products)
      .set({ stock: sql`${products.stock} - ${quantity}` })
      .where(and(eq(products.id, id), gte(products.stock, quantity)))
      .returning({ id: products.id });
    return updated.length > 0;
  }
}
```

`DrizzleDB`·`Tx`·`DbExecutor` 타입은 [drizzle-orm.md](drizzle-orm.md)에 있다. 트랜잭션 안에서만 부르는 메서드는 `tx: Tx`를 필수로 받는다. 안팎에서 모두 부르는 메서드만 `executor: DbExecutor = this.db`로 받는다. 기본값이 있으면 **`tx`를 빠뜨려도 컴파일되고, 조회와 저장이 오류 없이 트랜잭션 밖에서 실행된다.** 트랜잭션마다 `new OrderRepository(tx)`로 저장소를 새로 만들면 무엇에 의존하는지 생성자에서 보이지 않는다.

핵심: **Service/Repository는 HTTP framework(Fastify, NestJS)에 의존하지 않는다**. framework를 교체해도 비즈니스 로직은 그대로 유지된다.

결제 같은 외부 호출은 이 트랜잭션 안에 넣지 않는다. 응답을 기다리는 동안 재고 행이 잠겨 다른 주문이 모두 멈춘다. outbox의 테이블과 relay는 [message-queues.md](message-queues.md)에 정식 정의가 있다.

### 기능 사이의 호출

| 하려는 일 | 방법 |
|---|---|
| 다른 기능의 데이터를 **조회** | 내 Repository에서 그 테이블을 직접 조회·JOIN해도 된다. 다른 기능의 Repository 클래스는 가져오지 않는다 |
| 다른 기능의 **규칙이 들어간 값**(할인가, 이용 가능 여부 등)을 조회 | 그 기능의 Service나 규칙 함수를 부른다. 같은 조건을 내 쿼리에 다시 쓰지 않는다 |
| 다른 기능의 데이터를 **변경** | 그 기능의 Service를 부른다. 한 트랜잭션이어야 하면 `tx`를 마지막 인자로 넘긴다 |

같은 조회가 두 기능의 Repository에 똑같이 생기고 늘 함께 바뀐다면, 그 데이터를 맡은 기능의 Service로 옮긴다.

변경을 한곳으로 모으는 이유는 규칙이 바뀔 때 고칠 곳을 하나로 두기 위해서다. 주문 코드가 재고를 직접 줄이면, 상품 기능이 "예약 재고는 팔지 않는다"는 규칙을 더해도 주문은 옛 규칙으로 계속 줄인다. 한 줄짜리 `UPDATE`도 마찬가지다.

**두 기능이 서로의 Service를 부르게 되면** 경계가 잘못됐다는 신호다. 늘 함께 바뀌면 한 기능으로 합치고, 아니면 둘을 부르는 쪽(두 Service를 순서대로 부르는 새 Service)을 만들거나 [이벤트](#5-event-driven-architecture-선택적)로 알린다. `forwardRef`나 지연 import로 덮지 않는다.

## 3. Dependency Injection 원칙

BE 애플리케이션에서 DI는 다음 목적을 달성한다:

* **테스트 가능성** — 의존성을 fake나 mock으로 교체 가능
* **결합도 완화** — 필요한 협력 객체를 스스로 만들지 않고 생성자로 받는다
* **생명주기 관리** — singleton vs request-scoped 등

### 인터페이스는 언제 만드나

구현이 하나뿐이면 구체 클래스를 바로 주입한다. 테스트 대역이 필요하면 생성자에서 `Pick<ProductService, 'getPrices'>`처럼 쓰는 메서드만 뽑은 타입을 받는다. private 필드가 있는 클래스 타입에는 모양이 같은 객체를 넣을 수 없지만, `Pick`으로 뽑은 타입에는 넣을 수 있다. 인터페이스는 아래 둘 중 하나일 때 만들고, 쓰는 쪽이 실제로 부르는 메서드만 넣는다.

* 구현이 지금 둘 이상이다 (결제사 두 곳, 저장소 S3와 로컬)
* 결제·메일처럼 테스트에서 부를 수 없는 외부 서비스를 fake로 바꿔 끼운다

### SOLID를 백엔드 코드에서 읽는 법

| 원칙 | 확인할 것 |
|---|---|
| **S**ingle Responsibility | 이 클래스를 고치게 만드는 업무가 하나인가? "주문 정책"과 "정산 정책"이 같은 클래스를 고치면 나눈다 |
| **O**pen/Closed | 종류가 늘 때마다 같은 `switch`를 여러 곳에서 고치는가? 그렇다면 종류별 값이나 함수를 표 하나로 모은다 |
| **L**iskov Substitution | fake나 다른 구현이 같은 입력에 같은 종류의 결과와 오류를 내는가? |
| **I**nterface Segregation | 쓰지 않는 메서드까지 받는가? 함수 하나만 필요하면 그 함수만 받는다 |
| **D**ependency Inversion | 업무 규칙 파일이 DB·HTTP·외부 SDK를 import하는가? 그렇다면 값을 인자로 받게 바꾼다. 인터페이스를 만드는 것보다 먼저다 |

### DI 구현 방식 비교

| 방식 | 예시 | 특징 |
|------|------|------|
| **Constructor Injection** | `new OrderService(db, orderRepo, productService)` | 명시적, 테스트 용이 |
| **Decorator (Fastify)** | `fastify.decorate('orderService', ...)` | Fastify 인스턴스에 바인딩 |
| **DI Container (NestJS)** | `@Injectable()` + Module system | 자동 resolve, metadata 기반 |

> **Fastify Decorator 기반 DI**(`fastify.decorate`, `declare module 'fastify'`, 서비스 주입 패턴)는 [fastify/architecture.md](fastify/architecture.md#dependency-injection-via-decorators)에 정식 정의가 있다.
> 이 파일은 framework 중립 DI 원칙에 집중한다.

### 경계를 lint로 지키기

계층과 기능의 경계는 사람의 리뷰보다 lint가 확실하게 막는다. ESLint 코어 규칙 하나로 충분하고, `typescript-eslint`는 TypeScript 문법을 읽는 데만 쓴다.

```javascript
// eslint.config.js
import { defineConfig } from 'eslint/config';
import tseslint from 'typescript-eslint';

const httpFree = [
  { name: 'fastify', message: '서비스·저장소·규칙은 HTTP를 모른다. 요청 해석은 handler에서 한다.' },
  {
    name: '@nestjs/common',
    allowImportNames: ['Injectable', 'Inject', 'Logger'],
    message: 'HTTP 예외 대신 AppError 계열을 던진다.',
  },
];
const ownRepositoryOnly = {
  group: ['../*/*.repository.js'],
  message: '다른 기능의 저장소를 가져오지 않는다. 변경은 그 기능의 서비스로 한다.',
};

export default defineConfig(
  tseslint.configs.base,
  {
    files: ['src/modules/**/*.{service,repository}.ts'],
    rules: { 'no-restricted-imports': ['error', { paths: httpFree, patterns: [ownRepositoryOnly] }] },
  },
  {
    files: ['src/modules/**/*.rules.ts'],
    rules: {
      'no-restricted-imports': ['error', {
        paths: httpFree,
        patterns: [{
          group: ['drizzle-orm*', '**/db/**', '**/*.repository.js'],
          allowTypeImports: true, // 테이블에서 뽑은 타입은 써도 된다
          message: '규칙은 DB를 모른다. 필요한 값을 인자로 받는다.',
        }],
      }],
    },
  },
);
```

* 서비스에서 NestJS `HttpException`을 던지기로 한 프로젝트라면 `@nestjs/common` 항목을 뺀다
* 이미 위반이 많은 프로젝트에는 한 번에 켜지 말고, 새 기능 폴더부터 `files`에 넣는다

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

> **Fastify 기반 server 앱 디렉토리 구조**(plugins/, modules/, db/, errors/)는 [fastify/architecture.md](fastify/architecture.md#디렉토리-구조)에 정식 정의가 있다.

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

Turborepo의 기본값인 [Strict Mode](https://turborepo.dev/docs/crafting-your-repository/using-environment-variables)는 `env`에 적지 않은 변수를 태스크에 넘기지 않는다. 빌드·실행에 쓰는 변수가 있으면 그 태스크에도 적는다.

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

메모리 이벤트는 배포나 장애로 프로세스가 끝나면 사라진다. 주문 확인 메일처럼 **유실되면 안 되는 일**은 위 `OrderRepository.create`처럼 `outbox_events`에 함께 저장해 처리한다.

**규모가 커지면**: In-process EventEmitter → BullMQ (Redis-based job queue) → Kafka/RabbitMQ

## 6. 핵심 원칙 요약

1. **기능별 폴더, 그 안에서 계층** — Handler(HTTP) → Service(비즈니스) → Repository(데이터)
2. **업무 규칙은 순수 함수로** — DB와 HTTP 없이 실행되고 테스트된다
3. **다른 기능의 데이터는 그 기능의 Service로 바꾼다** — 조회는 직접 해도 된다
4. **Framework 의존성 격리** — Service/Repository는 HTTP framework 없이 작성
5. **명시적 DI** — 생성자 주입 또는 framework decorator/container
6. **Monorepo로 코드 공유** — DB 스키마, 타입, 상수를 FE-BE 간 공유
7. **이벤트로 결합도 낮추기** — 부가 기능(이메일, 통계)은 이벤트로 분리. 유실되면 안 되면 outbox

---

## Related

- [code-quality.md](code-quality.md) — 코드 품질 4원칙, 구조를 올리는 신호, 리뷰 점검표
- [fastify/architecture.md](fastify/architecture.md) — Fastify plugin 시스템, decorator DI, 디렉토리 구조
- [api-design.md](api-design.md) — REST 원칙, HTTP 컨벤션
- [domain-driven-design.md](domain-driven-design.md) — Aggregate·Bounded Context·레이어 분리
- [system-design.md](system-design.md) — 상위 시스템 구조·컴포넌트 배치
- [deployment.md](deployment.md) — 빌드·배포·환경 분리


