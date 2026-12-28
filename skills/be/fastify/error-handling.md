# Fastify Error Handling

> 이 파일은 **Fastify 5** (5.12.10 이상) 전용 구현을 다룬다.
> Framework-agnostic 에러 처리 이론(AppError 계층, Operational vs Programmer Error, 에러 처리 흐름)은 [../error-handling.md](../error-handling.md)를 참조하라.

## 목차

1. [setErrorHandler — 중앙 에러 핸들러](#seterrorhandler--중앙-에러-핸들러)
2. [Fastify Validation Error 처리](#fastify-validation-error-처리)
3. [onError Hook — Sentry 통합](#onerror-hook--sentry-통합)
4. [onResponse Hook — 요청 로깅](#onresponse-hook--요청-로깅)
5. [Related](#related)

## setErrorHandler — 중앙 에러 핸들러

Fastify의 `setErrorHandler`는 route handler에서 throw된 에러를 받아 HTTP 응답으로 변환한다. **한 곳에서 모든 에러를 처리**하여 일관성을 보장한다.

```typescript
// errors/http-status.ts — error handler와 Sentry가 같은 기준을 쓴다
import { AppError } from './base.js';

export function httpStatusOf(error: unknown): number {
  if (error instanceof AppError) return error.statusCode;

  // Fastify와 공식 plugin의 오류 코드는 FST_로 시작한다 (잘못된 JSON 400, 413, 415 등).
  // statusCode만 보고 통과시키면 외부 SDK의 401·402까지 우리 응답 코드가 된다
  const { code, statusCode } = (error ?? {}) as { code?: unknown; statusCode?: unknown };
  if (typeof code === 'string' && code.startsWith('FST_') && typeof statusCode === 'number') {
    return statusCode;
  }
  return 500;
}
```

```typescript
// plugins/error-handler.ts
import { STATUS_CODES } from 'node:http';
import fp from 'fastify-plugin';
import type { FastifyError, FastifyReply } from 'fastify';
import { AppError } from '../errors/base.js';
import { httpStatusOf } from '../errors/http-status.js';

function sendProblem(reply: FastifyReply, status: number, problem: Record<string, unknown>) {
  return reply
    .code(status)
    .type('application/problem+json')
    .send({ status, ...problem, instance: `/errors/${reply.request.id}` });
}

export default fp(async function errorHandlerPlugin(fastify) {
  fastify.setErrorHandler<FastifyError>((error, request, reply) => {
    // 1. Fastify validation error (형식 오류)
    if (error.validation) {
      request.log.info({ validation: error.validation }, 'Validation failed');

      return sendProblem(reply, 400, {
        type: 'https://api.example.com/problems/validation-error',
        title: 'Request validation failed',
        detail: error.message,
        errors: error.validation.map((v) => ({
          field: v.instancePath || v.params.missingProperty,
          message: v.message,
        })),
      });
    }

    const status = httpStatusOf(error);
    if (status >= 500) request.log.error({ err: error }, 'Request failed');
    else request.log.warn({ err: error }, 'Request rejected');

    // 2. Operational error (AppError 계열)
    if (error instanceof AppError) return sendProblem(reply, status, error.toJSON());

    // 3. Fastify·plugin이 던진 4xx
    if (status < 500) {
      return sendProblem(reply, status, {
        type: 'about:blank',
        title: STATUS_CODES[status],
        detail: error.message,
      });
    }

    // 4. Unexpected error (Programmer error)
    return sendProblem(reply, status, {
      type: 'https://api.example.com/problems/internal-error',
      title: 'Internal server error',
    });
  });

  // 등록되지 않은 경로는 setErrorHandler를 거치지 않는다
  fastify.setNotFoundHandler((_request, reply) =>
    sendProblem(reply, 404, { type: 'about:blank', title: 'Not Found' }),
  );
}, { name: 'error-handler-plugin' });
```

핵심 흐름:

1. **Fastify validation error** — `error.validation` 속성 존재 시 JSON Schema 위반
2. **AppError instanceof 체크** — custom error class는 `toJSON()`으로 직접 직렬화
3. **Fastify·plugin의 4xx** — 이 분기가 없으면 잘못된 JSON(400), 큰 body(413), 미지원 미디어 타입(415)이 모두 500이 된다
4. **Fallback** — 예상치 못한 에러는 500으로 감싸고 내부 정보 숨김

> **AppError 클래스 계층 설계**(`abstract class AppError`, `statusCode`, `isOperational`, `toJSON()`)는 [../error-handling.md](../error-handling.md#2-custom-error-classes-설계)에 정식 정의가 있다.
> 이 섹션은 Fastify `setErrorHandler` 통합 패턴에 집중한다.

## Fastify Validation Error 처리

Fastify는 route schema 위반 시 `error.validation` 속성에 Ajv validation 결과 배열을 담는다. 위 `setErrorHandler`의 첫 번째 분기가 이를 처리한다.

`validation` 배열의 각 항목은 다음 형태다:

```typescript
interface FastifySchemaValidationError {
  instancePath: string;      // 실패한 필드 경로 (JSON Pointer)
  schemaPath: string;        // 위반된 schema rule 경로
  keyword: string;           // required, type, format 등
  params: Record<string, unknown>;
  message?: string;
}
```

이를 RFC 9457 `errors` extension으로 변환하여 클라이언트가 필드별 에러를 처리할 수 있게 한다. Ajv 기본값은 첫 오류에서 멈춰 `errors`가 한 건뿐이다. 모든 필드의 오류가 필요하면 `ajv.customOptions.allErrors: true`를 켜되, 큰 배열 입력이 검증 비용을 키우지 않도록 `maxItems`·`bodyLimit`을 함께 둔다.

## onError Hook — Sentry 통합

`setErrorHandler`는 응답을 생성하는 반면, `onError` hook은 **사이드 이펙트**(메트릭 증가 등)에 사용한다. 응답이 나가기 전에 실행되므로 `reply.statusCode`가 아니라 error로 판단한다.

```typescript
fastify.addHook('onError', async (request, _reply, error) => {
  if (!error.validation && httpStatusOf(error) >= 500) {
    serverErrors.inc({ route: request.routeOptions.url ?? 'unknown' });
  }
});
```

Sentry 보고는 `onError`에서 직접 하지 않는다. `@sentry/node`의 `fastifyIntegration`이 오류를 자동으로 잡기 때문에 여기서 `captureException`을 또 부르면 보고 기준이 둘로 갈린다. 5xx만 보고하도록 `httpStatusOf`를 넘기는 설정은 [./observability.md](./observability.md#sentry-plugin)에 정식 정의가 있다.

## onResponse Hook — 요청 로깅

모든 응답 완료 시점에 실행된다. 성공/실패 여부와 무관하다. Fastify는 기본으로 `incoming request`·`request completed`(`statusCode`, `responseTime`)를 남기므로, 필드를 바꾸고 싶을 때만 기본 로그를 끄고 직접 남긴다.

```typescript
import Fastify, { LogController } from 'fastify';

const fastify = Fastify({
  logger: true,
  logController: new LogController({ disableRequestLogging: true }), // 두 번 찍히지 않게
});

fastify.addHook('onResponse', async (request, reply) => {
  request.log.info({
    method: request.method,
    route: request.routeOptions.url, // request.url은 쿼리스트링의 토큰까지 남긴다
    statusCode: reply.statusCode,
    responseTime: reply.elapsedTime,
  }, 'Request completed');
});
```

요청 ID는 `request.log`가 `reqId`로 자동 포함하므로 다시 넣지 않는다.

> **구조화된 로깅 원칙**(JSON, 요청 ID, 민감 정보 redact)과 **Pino logger 설정**은 [../observability.md](../observability.md#2-structured-logging-pino)와 [./observability.md](./observability.md#fastify--pino-설정)에 정식 정의가 있다.

## Related

- [../error-handling.md](../error-handling.md) — AppError 계층, Operational vs Programmer Error 분류
- [../api-design.md](../api-design.md#3-rfc-9457--problem-details-for-http-apis) — RFC 9457 표준 필드
- [./api-design.md](./api-design.md#problem-details-error-class-통합) — Handler에서 AppError 계열을 쓰는 방법
- [./observability.md](./observability.md) — Fastify + Pino, Sentry 설정
- [../resilience.md](../resilience.md) — Circuit Breaker, Retry (에러 핸들러에서 사용)
