# Error Handling

## 목차

1. [Centralized Error Handling 패턴](#1-centralized-error-handling-패턴)
2. [Custom Error Classes 설계](#2-custom-error-classes-설계)
3. [Framework-Level Error Handler 통합](#3-framework-level-error-handler-통합)
4. [Retry & Circuit Breaker 패턴](#4-retry--circuit-breaker-패턴)
5. [Structured Logging with Pino](#5-structured-logging-with-pino)
6. [에러 처리 원칙 요약](#6-에러-처리-원칙-요약)

## 1. Centralized Error Handling 패턴

에러 처리를 각 route handler에 분산시키지 않는다. **중앙 집중식 에러 처리**로 일관성을 보장한다.

### 에러 처리 흐름

```
Route Handler → throw Error
  ↓
Framework-level Error Handler (단일 지점)
  ↓
에러 분류 → 적절한 HTTP 응답 + 로깅
```

### 원칙

* **Handler에서는 에러를 throw만 한다** — 응답 형식 변환은 error handler가 담당
* **예상된 에러 vs 예상치 못한 에러를 구분한다** — 비즈니스 에러(404, 409)와 시스템 에러(500)를 다르게 처리
* **에러 정보를 클라이언트에 절대 과다 노출하지 않는다** — stack trace, 내부 경로, DB 쿼리 등

## 2. Custom Error Classes 설계

계층적 에러 클래스로 에러 유형을 체계화한다.

```typescript
// errors/base.ts
export interface AppErrorOptions {
  cause?: unknown;
  isOperational?: boolean;
}

export abstract class AppError extends Error {
  abstract readonly statusCode: number;
  abstract readonly type: string;
  readonly isOperational: boolean;

  constructor(
    // 문제 유형마다 고정된 문구. 바뀌는 값은 detail에 넣는다
    public readonly title: string,
    // 이번 발생 건의 설명. 응답에 그대로 나가므로 내부 정보는 넣지 않고 cause로 넘긴다
    public readonly detail: string,
    options: AppErrorOptions = {},
  ) {
    super(detail, options);
    this.name = this.constructor.name;
    this.isOperational = options.isOperational ?? true;
  }

  toJSON(): Record<string, unknown> {
    return {
      type: this.type,
      title: this.title,
      status: this.statusCode,
      detail: this.detail,
    };
  }
}

// errors/http.ts
export class BadRequestError extends AppError {
  readonly statusCode = 400;
  readonly type = 'https://api.example.com/problems/bad-request';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Bad request', detail, options);
  }
}

export class UnauthorizedError extends AppError {
  readonly statusCode = 401;
  readonly type = 'https://api.example.com/problems/unauthorized';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Authentication required', detail, options);
  }
}

export class ForbiddenError extends AppError {
  readonly statusCode = 403;
  readonly type = 'https://api.example.com/problems/forbidden';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Forbidden', detail, options);
  }
}

export class NotFoundError extends AppError {
  readonly statusCode = 404;
  readonly type = 'https://api.example.com/problems/not-found';
  constructor(resource: string, id: string | number) {
    super('Resource not found', `${resource} with id '${id}' does not exist.`);
  }
}

export class ConflictError extends AppError {
  readonly statusCode = 409;
  readonly type = 'https://api.example.com/problems/conflict';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Resource conflict', detail, options);
  }
}

// 형식은 맞지만 업무 규칙을 어긴 요청. 형식 오류(400)는 schema 검증이 먼저 거른다
export class BusinessRuleError extends AppError {
  readonly statusCode = 422;
  readonly type = 'https://api.example.com/problems/business-rule-violation';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Business rule violation', detail, options);
  }
}

export class RateLimitError extends AppError {
  readonly statusCode = 429;
  readonly type = 'https://api.example.com/problems/rate-limit-exceeded';
  constructor(retryAfterSeconds: number) {
    super('Rate limit exceeded', `Retry after ${retryAfterSeconds} seconds.`);
  }
}

export class ServiceUnavailableError extends AppError {
  readonly statusCode = 503;
  readonly type = 'https://api.example.com/problems/service-unavailable';
  constructor(detail: string, options?: AppErrorOptions) {
    super('Service unavailable', detail, options);
  }
}

// errors/domain.ts — 비즈니스 도메인 에러
export class InsufficientBalanceError extends AppError {
  readonly statusCode = 422;
  readonly type = 'https://api.example.com/problems/insufficient-balance';

  constructor(
    public readonly currentBalance: number,
    public readonly requiredAmount: number,
  ) {
    super(
      'Insufficient balance',
      `Current balance is ${currentBalance}, but ${requiredAmount} is required.`,
    );
  }

  override toJSON() {
    return {
      ...super.toJSON(),
      currentBalance: this.currentBalance,
      requiredAmount: this.requiredAmount,
    };
  }
}

export class InsufficientStockError extends AppError {
  readonly statusCode = 422;
  readonly type = 'https://api.example.com/problems/insufficient-stock';
  constructor(productId: number) {
    super('Insufficient stock', `Insufficient stock for product ${productId}.`);
  }
}
```

### Operational vs Programmer Errors

```typescript
// Operational Error: 예상된 에러 — 정상적인 에러 응답 반환
throw new NotFoundError('User', 123);

// Programmer Error: 버그 — 로깅 후 500 반환, 프로세스 재시작 고려
// TypeError, ReferenceError, null pointer 등
```

## 3. Framework-Level Error Handler 통합

Centralized error handling을 실제 HTTP framework에 통합하는 지점. Framework가 제공하는 global error handler에 다음 책임을 위임한다:

1. **Operational error(AppError) 분기** — `instanceof AppError`로 탐지, `statusCode`와 `toJSON()` 사용
2. **Framework validation error** — schema 위반을 400 + RFC 9457 응답으로 변환
3. **Framework가 던진 4xx** — 잘못된 JSON 400, 413, 415 등은 그 코드로 응답한다. 이 분기가 없으면 클라이언트 잘못이 모두 500이 된다
4. **Unexpected error fallback** — 500으로 감싸고 내부 정보 숨김. 외부 SDK 오류의 `statusCode`(결제사의 401·402 등)도 우리 응답이 아니라 상대의 응답이므로 그대로 내보내지 않는다
5. **로깅 분기** — 5xx는 error 레벨, 4xx는 warn 레벨

동시에 framework의 **error hook**에서는 응답 생성과 별개로 사이드 이펙트(Sentry 보고, 메트릭 증가)를 처리한다.

> **Fastify `setErrorHandler` + `onError` hook + `onResponse` hook** 구현(AppError 분기, validation error 변환, 요청 로깅)은 [fastify/error-handling.md](fastify/error-handling.md)에 정식 정의가 있다.
> 이 파일은 framework 중립 에러 처리 이론(AppError 계층, Operational vs Programmer Error 분류, 중앙 집중식 원칙)에 집중한다.

## 4. Retry & Circuit Breaker 패턴

> **Circuit Breaker / Retry 패턴**은 [resilience.md](resilience.md)에 정식 정의가 있다.
> 에러 핸들러에서 장애 대응이 필요하면 `resilience.md`의 `CircuitBreaker` 클래스와 `withRetry` 함수를 참조한다.

## 5. Structured Logging with Pino

> **로깅 원칙, 로그 레벨 표, 비즈니스 이벤트 로깅, 오류 serializer**는 [observability.md](observability.md#2-structured-logging-pino)에, **Fastify + Pino logger 설정**(redact paths, serializers, genReqId)은 [fastify/observability.md](fastify/observability.md#fastify--pino-설정)에 정식 정의가 있다.

에러 처리에서 지킬 것:

* **레벨** — 요청 처리 실패(5xx)와 외부 연동 실패는 `error`, 클라이언트 잘못(4xx)은 `warn`, 프로세스를 끝내야 하는 오류는 `fatal`
* **DB 오류를 그대로 남기지 않는다** — 드라이버 오류의 메시지에는 이메일·토큰 같은 바인딩 값이 들어 있다

## 6. 에러 처리 원칙 요약

1. **Fail fast** — 잘못된 입력은 가능한 한 빨리 거부한다 (validation layer)
2. **에러 전파는 throw** — return error pattern 대신 throw로 일관성 유지
3. **에러 정보는 계층적** — 내부 에러 → 외부 에러로 변환 시 내부 정보 은닉
4. **모든 에러에 context** — 요청 ID, userId, 관련 리소스 ID 포함
5. **재시도는 신중하게** — GET이거나 멱등키가 있는 호출만 재시도, 그 외는 바로 실패시킨다
6. **에러 모니터링** — 에러율 급증 시 알림, Sentry로 스택 트레이스 추적

---

## Related

- [fastify/error-handling.md](fastify/error-handling.md) — Fastify `setErrorHandler`, `onError`, `onResponse` hook 구현
- [resilience.md](resilience.md) — Circuit Breaker·Retry·Graceful degradation
- [observability.md](observability.md) — 로그 레벨·오류 serializer
- [api-design.md](api-design.md) — 에러 응답 포맷·RFC 9457
- [testing.md](testing.md) — 에러 핸들러 테스트
