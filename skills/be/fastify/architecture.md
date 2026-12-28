# Fastify Architecture

> 이 파일은 **Fastify** 전용 구현을 다룬다.
> Framework-agnostic 아키텍처 원칙(Layered, Service Layer, Event-Driven)은 [../architecture.md](../architecture.md)를 참조하라.

## 목차

1. [Plugin 기반 아키텍처](#plugin-기반-아키텍처)
2. [Encapsulation과 fastify-plugin](#encapsulation과-fastify-plugin)
3. [Plugin 등록 순서](#plugin-등록-순서)
4. [Dependency Injection via Decorators](#dependency-injection-via-decorators)
5. [디렉토리 구조](#디렉토리-구조)
6. [Related](#related)

## Plugin 기반 아키텍처

Fastify의 핵심은 **encapsulated plugin system**이다. 모든 것이 plugin이다.

### Plugin 종류

```
Application Plugin    — 비즈니스 로직 (routes, services)
Utility Plugin        — 공유 유틸리티 (DB 커넥션, auth, error handler)
Decorator Plugin      — Fastify 인스턴스 확장 (request.user, server.db)
```

## Encapsulation과 fastify-plugin

### Encapsulation 원칙

```typescript
// ✅ 자식 plugin은 부모의 decorator에 접근 가능
// ❌ 부모/형제 plugin은 자식의 decorator에 접근 불가

fastify.register(async function parent(instance) {
  instance.decorate('parentUtil', () => 'parent');

  instance.register(async function child(childInstance) {
    // ✅ 부모의 parentUtil 접근 가능
    childInstance.parentUtil();

    childInstance.decorate('childOnly', () => 'child');
  });

  // ❌ childOnly는 여기서 접근 불가
});
```

### fastify-plugin으로 캡슐화 해제

공유해야 하는 plugin은 `fastify-plugin`으로 감싼다:

```typescript
import fp from 'fastify-plugin';

// fp로 감싸면 부모 scope에 decorator가 노출됨
export default fp<{ databaseUrl: string }>(async function dbPlugin(fastify, { databaseUrl }) {
  const pool = new Pool({ connectionString: databaseUrl });
  fastify.decorate('db', drizzle(pool, { schema }));
}, {
  name: 'db-plugin',
  dependencies: [], // 의존하는 다른 plugin 명시
});
```

> pool 오류 처리와 종료까지 포함한 전체 `dbPlugin`은 [./resilience.md](./resilience.md#onclose-hook)에 정식 정의가 있다.

## Plugin 등록 순서

```typescript
// app.ts — 순서가 중요!
import Fastify, { type FastifyInstance, type FastifyServerOptions } from 'fastify';
import cors from '@fastify/cors';
import helmet from '@fastify/helmet';
import { genReqId } from './config/logger.js';
import authPlugin from './plugins/auth.js';
import authorizePlugin from './plugins/authorize.js';
import dbPlugin from './plugins/db.js';
import errorHandlerPlugin from './plugins/error-handler.js';
import lifecyclePlugin from './plugins/lifecycle.js';
import rateLimitPlugin from './plugins/rate-limit.js';
import redisPlugin from './plugins/redis.js';
import servicePlugin from './plugins/services.js';
import authRoutes from './modules/auth/index.js';
import healthRoutes from './modules/health/index.js';
import orderRoutes from './modules/orders/index.js';
import userRoutes from './modules/users/index.js';

// 설정은 인자로 받는다. plugin이 환경 변수를 직접 읽으면 테스트가 개발 DB에 붙을 수 있다
export interface BuildAppOptions {
  databaseUrl: string;
  redisUrl?: string; // 없으면 rate limit을 프로세스 메모리에 센다 (테스트용)
  accessSecret: string;
  refreshSecret: string;
  allowedOrigins: string[];
  trustProxy?: string[]; // 앞단 프록시의 CIDR
  logger?: FastifyServerOptions['logger'];
}

export async function buildApp(options: BuildAppOptions): Promise<FastifyInstance> {
  const app = Fastify({
    logger: options.logger ?? true,
    genReqId,
    trustProxy: options.trustProxy ?? false,
  });

  // 1. Infrastructure plugins (종료 상태, DB, Redis)
  await app.register(lifecyclePlugin);
  await app.register(dbPlugin, { databaseUrl: options.databaseUrl });
  if (options.redisUrl) await app.register(redisPlugin, { redisUrl: options.redisUrl });

  // 2. Utility plugins (error handler, 보안 헤더, CORS, rate limit, auth, services)
  await app.register(errorHandlerPlugin);
  await app.register(helmet);
  await app.register(cors, {
    origin: options.allowedOrigins,
    credentials: true,
    methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'], // 기본값은 GET·HEAD·POST뿐
  });
  await app.register(rateLimitPlugin, { redis: options.redisUrl ? app.redis : undefined });
  await app.register(authPlugin, options);
  await app.register(authorizePlugin, options);
  await app.register(servicePlugin);

  // 3. Application plugins (routes)
  await app.register(authRoutes, { prefix: '/api/v1/auth' });
  await app.register(userRoutes, { prefix: '/api/v1/users' });
  await app.register(orderRoutes, { prefix: '/api/v1/orders' });

  // 4. Health check (인프라 plugin 이후)
  await app.register(healthRoutes);

  return app;
}
```

순서 규칙: **Infrastructure → Utility → Application → Health**. 하위 plugin은 상위에 등록된 decorator에 접근할 수 있다. rate limit은 라우트보다 먼저 등록해야 모든 라우트에 걸린다.

## Dependency Injection via Decorators

> **Service Layer Pattern**(Handler → Service → Repository 3계층 분리 이유)은 [../architecture.md](../architecture.md#2-service-layer-pattern)에 정식 정의가 있다.
> 이 섹션은 Fastify decorator로 service를 주입하는 통합 패턴에 집중한다.

Fastify는 별도 DI 프레임워크 없이 **decorator**로 의존성을 주입한다.

```typescript
// plugins/services.ts — 기능들의 의존성을 조립하는 곳은 여기 하나다
import fp from 'fastify-plugin';
import { SessionService } from '../modules/auth/session.service.js';
import { OrderRepository } from '../modules/orders/order.repository.js';
import { OrderService } from '../modules/orders/order.service.js';
import { ProductRepository } from '../modules/products/product.repository.js';
import { ProductService } from '../modules/products/product.service.js';
import { UserService } from '../modules/users/user.service.js';

export default fp(async function servicePlugin(fastify) {
  const { db } = fastify;
  const sessionService = new SessionService(db);
  const userService = new UserService(db, sessionService);
  const productService = new ProductService(new ProductRepository(db));
  // 다른 기능에는 저장소가 아니라 서비스를 넘긴다
  const orderService = new OrderService(db, new OrderRepository(db), productService);

  // Fastify 인스턴스에 등록
  fastify.decorate('sessionService', sessionService);
  fastify.decorate('userService', userService);
  fastify.decorate('orderService', orderService);
}, {
  name: 'service-plugin',
  dependencies: ['db-plugin'],
});

// TypeScript 타입 확장
declare module 'fastify' {
  interface FastifyInstance {
    sessionService: SessionService;
    userService: UserService;
    orderService: OrderService;
  }
}
```

### Handler에서 사용

```typescript
export async function getOrder(request: FastifyRequest<{ Params: { id: number } }>) {
  // request.server를 통해 service 접근. 소유자 조건은 쿼리에 들어가고, 남의 주문이면 404
  const order = await request.server.orderService.findOwned(request.params.id, Number(request.user.sub));
  return { data: order };
}
```

### Route Handler에서의 계층 분리 예제

```typescript
// modules/orders/handler.ts — HTTP 관심사만
export async function createOrder(
  request: FastifyRequest<{ Body: { items: OrderItemInput[] } }>,
  reply: FastifyReply,
) {
  // 사용자 ID는 검증된 토큰에서만 얻는다. body의 userId를 쓰면 남의 계정으로 주문할 수 있다
  const userId = Number(request.user.sub);
  const order = await request.server.orderService.create(userId, request.body.items);
  return reply.code(201).send({ data: order });
}
```

Service/Repository 계층 구현은 framework-agnostic이므로 [../architecture.md](../architecture.md#2-service-layer-pattern)를 참조한다.

## 디렉토리 구조

Fastify 기반 BE 프로젝트의 권장 디렉토리 구조:

```
apps/server/
├── src/
│   ├── app.ts            # Fastify 인스턴스 생성 (buildApp)
│   ├── server.ts         # 환경 변수 읽기, 서버 시작 (listen, signal handler)
│   ├── plugins/          # Fastify plugins
│   │   ├── lifecycle.ts  # 종료 상태
│   │   ├── db.ts
│   │   ├── redis.ts
│   │   ├── auth.ts
│   │   ├── authorize.ts
│   │   ├── rate-limit.ts
│   │   ├── error-handler.ts
│   │   └── services.ts
│   ├── modules/          # 기능별 폴더
│   │   ├── orders/
│   │   │   ├── index.ts             # route plugin (route registration)
│   │   │   ├── schema.ts            # JSON Schema
│   │   │   ├── handler.ts           # request handlers
│   │   │   ├── order.service.ts     # 일의 순서와 트랜잭션 (framework-agnostic)
│   │   │   ├── order.rules.ts       # 업무 규칙. 계산·판단이 있을 때만
│   │   │   ├── order.rules.test.ts
│   │   │   └── order.repository.ts  # Data access (framework-agnostic)
│   │   ├── products/
│   │   ├── users/
│   │   ├── auth/
│   │   └── health/                  # index.ts 하나
│   ├── db/               # schema/, types.ts
│   └── errors/           # Custom error classes
└── package.json
```

핵심: **Fastify에 종속된 코드는 `plugins/`와 각 기능의 `index.ts`·`schema.ts`·`handler.ts`에만 둔다**. `*.service.ts`, `*.rules.ts`, `*.repository.ts`, `errors/`는 Fastify import 없이 작성한다.

* **라우트가 몇 개뿐이면** `handler.ts`를 만들지 않고 `index.ts`에 써도 된다. 핸들러가 길어져 등록 목록이 한눈에 안 보일 때 나눈다
* **`index.ts`는 route plugin이지 barrel이 아니다.** 서비스나 타입을 다시 내보내지 않고, 다른 기능은 `order.service.js`를 직접 import한다
* **여러 기능에 걸친 화면용 조회**(대시보드, 관리자 통계)는 그 화면 이름의 기능 폴더를 만들고 거기서 직접 조회한다
* **`@fastify/autoload`로 `modules/`를 읽으면** `index.ts`가 있는 폴더는 그 파일만 plugin으로 읽지만, 하위 폴더까지 내려가 거기 있는 파일도 모두 plugin으로 읽는다. 기능 안에 하위 폴더를 만들었으면 `maxDepth: 1`을 준다

## Related

- [../architecture.md](../architecture.md) — Layered architecture, Service Layer Pattern, Event-driven architecture 원칙
- [./api-design.md](./api-design.md) — Fastify Route plugin, JSON Schema, hooks
- [./security.md](./security.md) — `authPlugin`, `authorizePlugin`, `rateLimitPlugin` 구현
- [./error-handling.md](./error-handling.md) — `setErrorHandler`, error hooks
- [../domain-driven-design.md](../domain-driven-design.md) — Aggregate, Bounded Context
