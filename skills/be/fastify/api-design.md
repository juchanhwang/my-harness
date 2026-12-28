# Fastify API Design

> 이 파일은 **Fastify** 전용 구현을 다룬다.
> Framework-agnostic REST 원칙, HTTP 메소드/상태코드, RFC 9457 Problem Details 이론은 [../api-design.md](../api-design.md)를 참조하라.

## 목차

1. [Route Plugin 패턴](#route-plugin-패턴)
2. [JSON Schema 기반 Validation](#json-schema-기반-validation)
3. [Handler 패턴](#handler-패턴)
4. [Versioning via prefix](#versioning-via-prefix)
5. [Problem Details Error Class 통합](#problem-details-error-class-통합)
6. [Related](#related)

## Route Plugin 패턴

### 기능별 라우트 파일 구조

```
src/
  modules/
    users/
      index.ts          // route 등록 (plugin)
      schema.ts         // JSON Schema 정의
      handler.ts        // request handler
      user.service.ts   // 나머지 파일은 architecture.md 「디렉토리 구조」
    transactions/
      index.ts
      schema.ts
      handler.ts
```

### Route Plugin 예제

```typescript
// modules/users/index.ts
import type { FastifyInstance } from 'fastify';
import { createUserSchema, getUserSchema, listUsersSchema } from './schema.js';
import { createUser, getUser, listUsers } from './handler.js';

export default async function userRoutes(fastify: FastifyInstance) {
  // 가입만 공개. 나머지는 라우트마다 인증·인가를 붙인다
  fastify.post('/', { schema: createUserSchema }, createUser);
  fastify.get<{ Params: { id: number } }>('/:id', {
    schema: getUserSchema,
    preHandler: [fastify.authenticate],
  }, getUser);
  fastify.get('/', {
    schema: listUsersSchema,
    preHandler: [fastify.authenticate, fastify.authorize('admin')],
  }, listUsers);
}
```

> `authenticate`·`authorize` 구현은 [./security.md](./security.md#decorator-기반-authenticateauthorize)에 정식 정의가 있다.
> **Fastify Plugin 등록·encapsulation·hierarchy**는 [./architecture.md](./architecture.md#plugin-기반-아키텍처)에 정식 정의가 있다.
> 라우트를 `app.ts`에서 `register(..., { prefix })`로 마운트하는 방법, plugin 등록 순서, `fastify-plugin`으로 캡슐화 해제하는 패턴 모두 해당 문서 참조.

## JSON Schema 기반 Validation

Fastify는 **JSON Schema**를 1급 시민으로 지원한다. `schema` 옵션에 정의하면 request validation과 response serialization이 자동으로 이루어진다.

### 기본 Schema 예제

```typescript
// modules/users/schema.ts
export const createUserSchema = {
  body: {
    type: 'object',
    required: ['email', 'password', 'name'],
    additionalProperties: false,
    properties: {
      email: { type: 'string', format: 'email', maxLength: 320 },
      password: { type: 'string', minLength: 15, maxLength: 100 }, // MFA가 필수면 8자까지 낮출 수 있다
      name: { type: 'string', minLength: 2, maxLength: 100 },
    },
  },
  response: {
    201: {
      type: 'object',
      properties: {
        data: {
          type: 'object',
          properties: {
            id: { type: 'integer' },
            email: { type: 'string' },
            name: { type: 'string' },
            createdAt: { type: 'string', format: 'date-time' },
          },
        },
      },
    },
  },
} as const;

export const getUserSchema = {
  params: {
    type: 'object',
    required: ['id'],
    // 문자열 '123'은 숫자로 변환된다. 상한은 PostgreSQL integer 최댓값이다. 넘으면 DB 오류(22003)로 500이 된다
    properties: { id: { type: 'integer', minimum: 1, maximum: 2_147_483_647 } },
  },
  // response를 정의해야 passwordHash 같은 필드가 걸러진다
  response: { 200: createUserSchema.response[201] },
} as const;
```

`additionalProperties: false`여도 Fastify 기본값은 없는 필드를 **거부하지 않고 조용히 제거**한다. 거부하려면 `ajv.customOptions.removeAdditional: false`를 켠다.

### Pagination/Filtering Schema

```typescript
// $ref로 쓰는 공통 schema는 라우트보다 먼저 fastify.addSchema(transactionSchema)로 등록한다.
// 등록하지 않으면 서버가 시작되지 않는다
export const transactionSchema = {
  $id: 'transaction',
  type: 'object',
  properties: {
    id: { type: 'integer' },
    amount: { type: 'integer' },
    status: { type: 'string' },
    createdAt: { type: 'string', format: 'date-time' },
  },
} as const;

export const listTransactionsSchema = {
  querystring: {
    type: 'object',
    properties: {
      cursor: { type: 'string' },
      limit: { type: 'integer', minimum: 1, maximum: 100, default: 20 },
      status: { type: 'string', enum: ['pending', 'completed', 'failed'] },
      minAmount: { type: 'number', minimum: 0 },
      // 허용한 값만 받는다. 임의의 컬럼 이름을 정렬에 넘기지 않게 한다
      sort: { type: 'string', enum: ['createdAt', '-createdAt', 'amount', '-amount'], default: '-createdAt' },
    },
  },
  response: {
    200: {
      type: 'object',
      properties: {
        data: {
          type: 'array',
          items: { $ref: 'transaction#' },
        },
        pagination: {
          type: 'object',
          properties: {
            nextCursor: { type: 'string', nullable: true },
            hasMore: { type: 'boolean' },
            limit: { type: 'integer' },
          },
        },
      },
    },
  },
} as const;
```

> **Pagination 전략 비교**(Cursor vs Offset), **Filtering/Sorting query parameter 컨벤션**은 [../api-design.md](../api-design.md#5-pagination-filtering-sorting)에 정식 정의가 있다.

### JSON Schema의 장점

* **Validation 자동화** — 스키마 위반 시 Fastify가 400 응답 자동 생성
* **Response serialization** — 응답 객체가 스키마에 정의된 필드만 포함하도록 자동 필터링 (민감 정보 유출 방지)
* **OpenAPI 문서 생성** — `@fastify/swagger`로 자동 문서화
* **TypeScript 통합** — `typebox`와 `@fastify/type-provider-typebox` 사용 시 타입 자동 추론

## Handler 패턴

```typescript
// modules/users/handler.ts
import type { FastifyRequest, FastifyReply } from 'fastify';
import { NotFoundError } from '../../errors/http.js';

export async function getUser(
  request: FastifyRequest<{ Params: { id: number } }>,
  reply: FastifyReply,
) {
  const { id } = request.params;
  const isAdmin = request.user.role !== 'user';

  // 남의 ID면 존재 여부를 알리지 않도록 403이 아니라 404
  if (!isAdmin && Number(request.user.sub) !== id) {
    throw new NotFoundError('User', id);
  }

  const user = await request.server.userService.findById(id);
  if (!user) {
    throw new NotFoundError('User', id);
  }

  return reply.send({ data: user });
}
```

핵심:
* **사용자 ID는 `request.user.sub`에서** — body·query·일반 헤더로 온 사용자 ID는 누구나 바꿀 수 있다
* **Handler는 HTTP 관심사만** — 비즈니스 로직은 `request.server.<service>` 호출
* **에러는 throw** — reply에서 에러 응답을 직접 만들지 말고 `setErrorHandler`에게 위임
* **타입 안전** — `FastifyRequest<{ Params, Body, Querystring }>` generics로 request 타입 명시

## Versioning via prefix

```typescript
// Fastify prefix로 버전 관리
fastify.register(userRoutesV1, { prefix: '/api/v1' });
fastify.register(userRoutesV2, { prefix: '/api/v2' });
```

> **API Versioning 전략 비교**(URL vs Header)와 선택 근거는 [../api-design.md](../api-design.md#4-versioning-전략)에 정식 정의가 있다.

## Problem Details Error Class 통합

에러 클래스는 [../error-handling.md](../error-handling.md#2-custom-error-classes-설계)의 `AppError` 계열 한 벌만 쓴다. Fastify용으로 따로 만들면 `setErrorHandler`의 `instanceof AppError` 검사에 걸리지 않아 404가 500으로 나간다.

```typescript
// 새 문제 유형이 필요하면 AppError를 상속한다: type·title은 고정, 바뀌는 값은 detail
import { AppError } from '../errors/base.js';

export class OrderNotCancellableError extends AppError {
  readonly statusCode = 422;
  readonly type = 'https://api.example.com/problems/order-not-cancellable';

  constructor(orderId: number) {
    super('Order not cancellable', `Order ${orderId} has already been shipped.`);
  }
}
```

상태 코드를 정하는 곳:

* **400** — JSON Schema 위반. Fastify가 던지고 error handler가 변환하므로 handler에서 만들지 않는다
* **404 / 409** — `NotFoundError`, `ConflictError`
* **422** — 형식은 맞지만 업무 규칙 위반. `BusinessRuleError`나 위와 같은 도메인 에러
* **`instance`** — error handler가 요청 ID로 채워 로그와 이어지게 한다

> **RFC 9457 표준 필드**(type, title, status, detail, instance)는 [../api-design.md](../api-design.md#3-rfc-9457--problem-details-for-http-apis)에, 응답으로 변환하는 `setErrorHandler`는 [./error-handling.md](./error-handling.md#seterrorhandler--중앙-에러-핸들러)에 정식 정의가 있다.

## Related

- [../api-design.md](../api-design.md) — REST 원칙, HTTP 컨벤션, RFC 9457 이론
- [./architecture.md](./architecture.md) — Fastify plugin 등록·hierarchy
- [./error-handling.md](./error-handling.md) — `setErrorHandler`, validation error 처리
- [./security.md](./security.md) — `preHandler` 기반 인증·JSON Schema validation
- [./testing.md](./testing.md) — `app.inject()` 기반 라우트 테스트
