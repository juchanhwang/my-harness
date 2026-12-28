# NestJS Error Handling

> 이 파일은 **NestJS 12** 기준이다. 11(11.2.13 이상)에서 다른 점은 해당 위치에 표시한다.
> Framework-agnostic 에러 분류(Operational vs Programmer), `AppError` 계층 설계, Pino 로깅 패턴은 [../error-handling.md](../error-handling.md)에 정식 정의가 있다.

## 목차

1. [NestJS 에러 레이어 개요](#nestjs-에러-레이어-개요)
2. [`HttpException` 계층](#httpexception-계층)
3. [Built-in HTTP Exception 목록](#built-in-http-exception-목록)
4. [Custom Exception 설계](#custom-exception-설계)
5. [Exception Filter](#exception-filter)
6. [Global Filter 등록 (`APP_FILTER` vs `useGlobalFilters`)](#global-filter-등록)
7. [RFC 9457 Problem Details 구현](#rfc-9457-problem-details-구현)
8. [ValidationPipe 에러 포맷 커스터마이징](#validationpipe-에러-포맷-커스터마이징)
9. [Logging 통합 (Pino)](#logging-통합-pino)
10. [Sentry 통합](#sentry-통합)
11. [안티패턴](#안티패턴)
12. [Related](#related)
13. [References](#references-공식-문서)

> **에러 분류 이론**(Operational vs Programmer, `AppError` 계층, Centralized Error Handling 패턴)은 [../error-handling.md](../error-handling.md#1-centralized-error-handling-패턴)에 정식 정의가 있다.
> 이 파일은 NestJS `HttpException` + `ExceptionFilter` 통합과 RFC 9457 형식화에 집중한다.

## NestJS 에러 레이어 개요

공식 문서 인용: *"Nest comes with a built-in exceptions layer which is responsible for processing all unhandled exceptions across an application. When an exception is not handled by your application code, it is caught by this layer, which then automatically sends an appropriate user-friendly response."*

기본 동작:

- `HttpException` (또는 그 하위 클래스)이 throw 되면 → 해당 status와 body로 응답
- 그 외 예외는 500 `Internal Server Error`로 응답
- `HttpException` 계열은 **기본 로그를 남기지 않는다** (공식 인용: *"the exception filter does not log built-in exceptions like HttpException ... they are treated as part of the normal application flow"*). `IntrinsicException`을 상속하므로.

## `HttpException` 계층

```typescript
import { HttpException, HttpStatus } from '@nestjs/common';

throw new HttpException('Forbidden', HttpStatus.FORBIDDEN);
```

생성자 signature (공식):

```typescript
new HttpException(
  response: string | object, // body가 될 값
  status: number,             // HTTP status
  options?: { cause?: unknown; description?: string }, // ← 세 번째 옵션 (Node.js Error cause)
)
```

- `response`가 `string`이면 body는 `{ statusCode, message }` 형태
- `response`가 `object`면 그 객체가 그대로 body가 됨
- `cause`는 Node.js `Error.cause` 표준. 직렬화되지 않고 **로깅용**

예시 — 원본 에러를 cause로 넘기기:

```typescript
try {
  await this.repository.save(entity);
} catch (error) {
  throw new HttpException(
    { status: HttpStatus.CONFLICT, error: 'duplicate email' },
    HttpStatus.CONFLICT,
    { cause: error },
  );
}
```

## Built-in HTTP Exception 목록

공식 문서에 명시된 전체 목록 (모두 `@nestjs/common`에서 import):

| Exception | Status | 용도 |
|---|---|---|
| `BadRequestException` | 400 | 클라이언트 요청 형식 오류 |
| `UnauthorizedException` | 401 | 인증 실패 (토큰 없음/만료) |
| `ForbiddenException` | 403 | 인가 실패 (권한 부족) |
| `NotFoundException` | 404 | 리소스 없음 |
| `MethodNotAllowedException` | 405 | |
| `NotAcceptableException` | 406 | |
| `RequestTimeoutException` | 408 | |
| `ConflictException` | 409 | 중복/버전 충돌 |
| `GoneException` | 410 | |
| `HttpVersionNotSupportedException` | 505 | |
| `PayloadTooLargeException` | 413 | |
| `UnsupportedMediaTypeException` | 415 | |
| `UnprocessableEntityException` | 422 | 구문은 맞지만 의미상 처리 불가 |
| `PreconditionFailedException` | 412 | |
| `MisdirectedException` | 421 | |
| `InternalServerErrorException` | 500 | |
| `NotImplementedException` | 501 | |
| `BadGatewayException` | 502 | 외부 의존성 실패 |
| `ServiceUnavailableException` | 503 | |
| `GatewayTimeoutException` | 504 | |
| `ImATeapotException` | 418 | (농담) |

```typescript
import { NotFoundException } from '@nestjs/common';

const user = await this.usersRepo.findById(id);
if (!user) {
  throw new NotFoundException(`User with id ${id} not found`);
}
```

Built-in 예외는 status가 정해져 있어 옵션이 **두 번째** 인자다 (`HttpException`은 세 번째):

```typescript
throw new BadRequestException('Invalid payload', {
  cause: new Error('parse error'),
  description: 'JSON schema validation failed',
});
// → { message: 'Invalid payload', error: 'JSON schema validation failed', statusCode: 400 }
```

## Custom Exception 설계

공식 문서 인용: *"If you do need to create customized exceptions, it's good practice to create your own exceptions hierarchy, where your custom exceptions inherit from the base HttpException class."*

두 가지 접근이 있다. 도메인 에러는 [../error-handling.md](../error-handling.md#2-custom-error-classes-설계)가 정의한 **framework-agnostic `AppError` 계층**을 쓴다. `type`과 `detail`이 이미 있어 RFC 9457 응답으로 바로 옮길 수 있고, HTTP가 아닌 곳(큐 worker, microservice)에서도 그대로 쓸 수 있다. Nest는 `AppError`를 모르므로 아래 [`ProblemDetailsFilter`](#problem-details-filter)가 반드시 등록되어 있어야 한다. 없으면 모두 500이 된다.

### 권장: `AppError` 기반 Domain Error

```typescript
// src/common/errors/duplicate-email.error.ts
import { AppError } from './app-error'; // ../error-handling.md의 AppError

export class DuplicateEmailError extends AppError {
  readonly statusCode = 409;
  readonly type = 'https://api.example.com/problems/duplicate-email';

  constructor() {
    // title은 유형마다 고정한다. 이메일 값은 응답과 로그에 남으므로 넣지 않는다
    super('Duplicate email', 'This email address is already in use.');
  }
}
```

### Service에서 사용

```typescript
@Injectable()
export class OrdersService {
  // userId는 요청 body가 아니라 guard가 채운 user.id를 controller에서 넘긴다
  async createOrder(userId: string, amount: number): Promise<Order> {
    const balance = await this.wallet.getBalance(userId);
    if (balance < amount) {
      throw new InsufficientBalanceError(balance, amount); // ../error-handling.md에 정의
    }
    // ...
  }
}
```

> **Service layer에서 HTTP 예외를 throw 해도 되는가?** 엄격한 hexagonal architecture 관점에서는 Service가 HTTP를 알아선 안 된다. 실무에서는 두 가지 선택이 있다:
>
> 1. **`AppError` 계층 (기본)**: Service는 domain error를 throw → Filter가 HTTP 응답으로 매핑 (도메인 재사용, GraphQL/CLI 등 multi-transport에 적합)
> 2. **`HttpException` 계열**: Service가 `NotFoundException` 등을 바로 throw → Nest가 자동 매핑 (소규모 서비스에 적합)
>
> `ProblemDetailsFilter`는 둘 다 같은 형식으로 응답하므로 섞여 있어도 된다. 다만 한 도메인 에러를 두 방식으로 정의하지 않는다.

## Exception Filter

전역 JSON 포맷을 커스터마이징하려면 filter를 작성한다. 아래 두 예시는 filter 작성법을 보이는 것이고, 운영에는 응답·로그·Sentry 보고를 한 번에 처리하는 [`ProblemDetailsFilter`](#problem-details-filter) 하나를 쓴다.

```typescript
// src/common/filters/http-exception.filter.ts
import {
  ArgumentsHost,
  Catch,
  ExceptionFilter,
  HttpException,
} from '@nestjs/common';
import type { Request, Response } from 'express';

@Catch(HttpException)
export class HttpExceptionFilter implements ExceptionFilter<HttpException> {
  catch(exception: HttpException, host: ArgumentsHost): void {
    const ctx = host.switchToHttp();
    const response = ctx.getResponse<Response>();
    const request = ctx.getRequest<Request>();
    const status = exception.getStatus();
    const body = exception.getResponse();

    response.status(status).json({
      ...(typeof body === 'object' ? body : { message: body }),
      statusCode: status,
      timestamp: new Date().toISOString(),
      path: request.path, // request.url은 쿼리스트링(토큰 등)을 포함한다
    });
  }
}
```

> **Fastify 사용 시**: 공식 경고 인용 — *"If you are using `@nestjs/platform-fastify` you can use `response.send()` instead of `response.json()`."*

### `@Catch()` decorator

- `@Catch(HttpException)` — `HttpException`과 그 하위만
- `@Catch(HttpException, RpcException)` — 여러 타입
- `@Catch()` — 모든 예외 (parameter 없음)

> **공식 경고**: *"When combining an exception filter that catches everything with a filter that is bound to a specific type, the 'Catch anything' filter should be declared first to allow the specific filter to correctly handle the bound type."*

### Catch-everything (HttpAdapterHost 활용)

플랫폼 독립적인 filter:

```typescript
// src/common/filters/all-exceptions.filter.ts
import {
  ArgumentsHost,
  Catch,
  ExceptionFilter,
  HttpException,
  HttpStatus,
  Logger,
} from '@nestjs/common';
import { HttpAdapterHost } from '@nestjs/core';

@Catch()
export class AllExceptionsFilter implements ExceptionFilter {
  private readonly logger = new Logger(AllExceptionsFilter.name);

  constructor(private readonly httpAdapterHost: HttpAdapterHost) {}

  catch(exception: unknown, host: ArgumentsHost): void {
    const { httpAdapter } = this.httpAdapterHost;
    const ctx = host.switchToHttp();

    const httpStatus =
      exception instanceof HttpException
        ? exception.getStatus()
        : HttpStatus.INTERNAL_SERVER_ERROR;

    const [path] = httpAdapter.getRequestUrl(ctx.getRequest()).split('?');

    if (httpStatus >= 500) {
      this.logger.error(
        {
          err: exception,
          path,
          statusCode: httpStatus,
        },
        'Unhandled exception',
      );
    }

    const body = {
      statusCode: httpStatus,
      timestamp: new Date().toISOString(),
      path,
      message:
        exception instanceof HttpException
          ? exception.getResponse()
          : 'Internal Server Error',
    };

    httpAdapter.reply(ctx.getResponse(), body, httpStatus);
  }
}
```

> **`AllExceptionsFilter`는 왜 `HttpAdapterHost`를 쓰는가?** 공식 문서는 이 필터를 "platform-agnostic"하게 만들기 위해 HTTP adapter를 주입받아 `httpAdapter.reply()`를 호출한다. Express/Fastify 어느 것을 써도 동일하게 동작한다.

## Global Filter 등록

두 가지 방법이 있다. 공식 문서 인용: *"global filters registered from outside of any module (with `useGlobalFilters()`) cannot inject dependencies."*

### 1. `useGlobalFilters` (DI 불가)

```typescript
// main.ts
const app = await NestFactory.create(AppModule);
app.useGlobalFilters(new AllExceptionsFilter(app.get(HttpAdapterHost)));
await app.listen(process.env.PORT ?? 3000);
```

문제: 다른 provider(예: Logger, Sentry client)를 주입받을 수 없다.

### 2. `APP_FILTER` provider (DI 가능 — 권장)

```typescript
// src/app.module.ts
import { Module } from '@nestjs/common';
import { APP_FILTER } from '@nestjs/core';
import { ProblemDetailsFilter } from './common/filters/problem-details.filter';

@Module({
  providers: [{ provide: APP_FILTER, useClass: ProblemDetailsFilter }],
})
export class AppModule {}
```

> **예외 하나에는 filter가 하나만 실행된다.** 로그용·Sentry용·응답용 filter를 따로 등록하면 그중 하나만 돌고, 응답을 보내지 않는 filter가 걸리면 요청이 timeout까지 멈춘다. 책임을 한 filter에 모은다.
>
> 특정 타입 filter를 함께 등록한다면 catch-all을 먼저 선언한다. 공식 경고: *"The 'Catch anything' filter should be declared first."*

## RFC 9457 Problem Details 구현

NestJS가 기본 제공하는 `{ statusCode, message }` 포맷은 RFC 9457 (Problem Details for HTTP APIs)을 따르지 않는다. 실무에서는 RFC 9457로 통일하는 것이 국제 표준에 부합한다.

> **RFC 9457 원칙과 필드 정의**는 [../api-design.md#3-rfc-9457--problem-details-for-http-apis](../api-design.md#3-rfc-9457--problem-details-for-http-apis)에 정식 정의가 있다. 요약: `type`, `title`, `status`, `detail`, `instance` 필드 + extension.

### Problem Details Filter

```typescript
// src/common/filters/problem-details.filter.ts
import { STATUS_CODES } from 'node:http';
import { ArgumentsHost, Catch, HttpException, Logger } from '@nestjs/common';
import { BaseExceptionFilter } from '@nestjs/core';
import * as Sentry from '@sentry/nestjs';
import { AppError } from '../errors/app-error';

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail?: string;
  instance: string;
  [key: string]: unknown; // extension members
}

@Catch()
export class ProblemDetailsFilter extends BaseExceptionFilter {
  private readonly logger = new Logger(ProblemDetailsFilter.name);

  override catch(exception: unknown, host: ArgumentsHost): void {
    const httpAdapter = this.httpAdapterHost!.httpAdapter; // APP_FILTER로 등록하면 주입된다
    const ctx = host.switchToHttp();
    const res = ctx.getResponse<unknown>();
    // 쿼리스트링에는 토큰이 들어 있을 수 있어 뺀다
    const [instance = '/'] = httpAdapter.getRequestUrl(ctx.getRequest()).split('?');
    const problem = this.toProblem(exception, instance);

    if (problem.status >= 500) {
      Sentry.captureException(exception); // 4xx는 정상 흐름이라 보내지 않는다
      this.logger.error({ err: exception, statusCode: problem.status }, 'Request failed');
    } else {
      this.logger.warn({ err: exception, statusCode: problem.status }, 'Request rejected');
    }

    if (httpAdapter.isHeadersSent(res)) {
      super.catch(exception, host); // 스트리밍 중 실패: 응답을 다시 쓸 수 없어 연결만 정리한다
      return;
    }
    httpAdapter.setHeader(res, 'Content-Type', 'application/problem+json');
    // NestJS 11에서는 JSON.stringify(problem)을 넘긴다 (아래 설명)
    httpAdapter.reply(res, problem, problem.status);
  }

  private toProblem(exception: unknown, instance: string): ProblemDetails {
    if (exception instanceof AppError) {
      return { ...exception.toJSON(), instance };
    }

    if (exception instanceof HttpException) {
      const status = exception.getStatus();
      const response = exception.getResponse();
      const body: Record<string, unknown> =
        typeof response === 'string' ? { message: response } : { ...response };
      // Nest 기본 필드는 problem 필드로 옮기고, 나머지(code, errors 등)만 extension으로 남긴다
      const {
        type, title, detail, message,
        error: _error, statusCode: _statusCode, status: _status,
        ...extensions
      } = body;

      return {
        ...extensions, // 먼저 펼쳐야 아래 표준 필드를 덮어쓰지 못한다
        type: typeof type === 'string' ? type : 'about:blank',
        title: typeof title === 'string' ? title : (STATUS_CODES[status] ?? 'Error'),
        status,
        detail: toDetail(detail ?? message),
        instance,
      };
    }

    // body-parser 등이 던지는 http-errors (413, 잘못된 JSON 400)
    if (this.isHttpError(exception) && exception.statusCode < 500) {
      return {
        type: 'about:blank',
        title: STATUS_CODES[exception.statusCode] ?? 'Error',
        status: exception.statusCode,
        detail: exception.message,
        instance,
      };
    }

    return {
      type: 'about:blank',
      title: 'Internal Server Error',
      status: 500,
      detail: 'An unexpected error occurred', // 원래 메시지는 로그에만 남긴다
      instance,
    };
  }
}

// ValidationPipe 기본 오류의 message는 문자열 배열이다
function toDetail(value: unknown): string | undefined {
  if (typeof value === 'string') return value;
  return Array.isArray(value) ? value.join('; ') : undefined;
}
```

공식 `Content-Type`은 `application/problem+json` (RFC 9457 §3.1). 반드시 설정해야 한다.

> **NestJS 11에서 다른 점 (Express adapter)**:
> - `httpAdapter.reply()`가 객체 body의 4xx·5xx 응답에서 `Content-Type`을 `application/json`으로 덮어쓴다. `httpAdapter.reply(res, JSON.stringify(problem), problem.status)`처럼 문자열을 넘기면 유지된다.
> - body 크기 초과(413)가 `HttpException`으로 변환되지 않은 채 filter에 온다. `isHttpError` 분기가 없으면 500이 된다.
>
> 이 filter는 HTTP 전용이다. microservice를 함께 띄우면 [./microservices.md](./microservices.md#hybrid-application)의 분기를 추가한다.

## ValidationPipe 에러 포맷 커스터마이징

기본 `ValidationPipe`는 에러 메시지를 배열로 반환한다. RFC 9457 확장 필드(`errors[]`)로 세분화하려면 `exceptionFactory`를 사용한다.

```typescript
// main.ts
import { BadRequestException, ValidationError, ValidationPipe } from '@nestjs/common';

app.useGlobalPipes(
  new ValidationPipe({
    whitelist: true,
    forbidNonWhitelisted: true,
    transform: true,
    exceptionFactory: (errors: ValidationError[]) =>
      new BadRequestException({
        type: 'https://api.example.com/problems/validation-error',
        title: 'Validation Failed',
        detail: 'One or more fields are invalid',
        errors: flattenErrors(errors),
      }),
  }),
);

function flattenErrors(
  errors: readonly ValidationError[],
  parentPath = '',
): Array<{ field: string; messages: string[] }> {
  const result: Array<{ field: string; messages: string[] }> = [];
  for (const error of errors) {
    const path = parentPath ? `${parentPath}.${error.property}` : error.property;
    if (error.constraints) {
      result.push({ field: path, messages: Object.values(error.constraints) });
    }
    if (error.children?.length) {
      result.push(...flattenErrors(error.children, path));
    }
  }
  return result;
}
```

응답 예시:

```json
{
  "type": "https://api.example.com/problems/validation-error",
  "title": "Validation Failed",
  "status": 400,
  "detail": "One or more fields are invalid",
  "instance": "/api/users",
  "errors": [
    { "field": "email", "messages": ["email must be an email"] },
    { "field": "password", "messages": ["password must be longer than or equal to 8 characters"] }
  ]
}
```

## Logging 통합 (Pino)

공식 문서 인용: *"the exception filter does not log built-in exceptions like HttpException ... if you want to log these exceptions, you can create a custom exception filter."*

> **Pino 로깅 원칙, 로그 레벨, 민감정보 redact, serializer**는 [../observability.md#2-structured-logging-pino](../observability.md#2-structured-logging-pino)에 정식 정의가 있다.
>
> `nestjs-pino` 통합 설정은 [./observability.md](./observability.md#logging-nestjs-pino-설정)에서 다룬다.

Filter에서 로깅할 때 원칙 (위 [`ProblemDetailsFilter`](#problem-details-filter)가 이대로 한다):

1. **4xx는 warn 레벨**, **5xx는 error 레벨** — `pino-http`의 `customLogLevel`과 같은 기준
2. `err` 필드에 원본 exception을 그대로 — `err` serializer가 stack trace 포함 직렬화
3. 요청 ID(`reqId`)는 `nestjs-pino`가 자동으로 붙인다. filter에서 따로 넣지 않는다
4. 민감 정보는 redact만으로 막히지 않는다. DB 오류의 `message`·`detail`에는 바인딩 값(이메일, 비밀번호 해시)이 문자열로 들어 있으므로 [커스텀 `err` serializer](./observability.md#민감정보-redact)가 필요하다

로깅만 하는 filter를 따로 만들지 않는다. 예외 하나에는 filter가 하나만 실행된다.

## Sentry 통합

> **Sentry 통합 원칙**(5xx만 전송, PII 제거, breadcrumb)은 [../observability.md#5-error-tracking-sentry](../observability.md#5-error-tracking-sentry)에 정식 정의가 있다.

공식 SDK는 `@sentry/nestjs`다. 초기화(`instrument.ts`, `SentryModule`)는 [./observability.md](./observability.md#sentry-통합)에 있다.

보고는 위 [`ProblemDetailsFilter`](#problem-details-filter)에서 한다. 응답 status를 정한 자리에서 5xx만 보낸다:

```typescript
if (problem.status >= 500) {
  Sentry.captureException(exception);
}
```

SDK의 `SentryGlobalFilter`는 함께 등록하지 않는다. 이 filter는 `HttpException`이면 5xx도 보고하지 않고, `AppError`는 4xx도 보고한다.

> **주의**: 4xx를 Sentry에 보내지 마라. `NotFoundException`, `BadRequestException`은 정상적인 비즈니스 흐름이며, Sentry 쿼터만 낭비된다.

## 안티패턴

### 1. `try/catch`로 에러를 삼키기

```typescript
// ❌ 에러를 먹어서 filter로 전파되지 않음
async findAll(): Promise<Cat[]> {
  try {
    return await this.service.findAll();
  } catch (error) {
    console.error(error); // 로그만 찍고 빈 배열 반환
    return [];
  }
}
```

공식 문서 인용: *"Filters are only executed if any uncaught exception occurs."* `try/catch`로 잡힌 예외는 filter에 도달하지 않는다. 정말 의도적으로 복구하는 경우가 아니면 throw 하라.

### 2. 5xx를 Service에서 직접 생성

```typescript
// ❌ 예상치 못한 상황을 500으로 wrap
throw new InternalServerErrorException('Database error');
```

500은 **예상치 못한** 프로그래머 에러다. Service는 의도된 에러만 throw 하고, 나머지는 그대로 흘려보내 `ProblemDetailsFilter`가 500으로 매핑하게 하라.

### 3. Global filter를 `useGlobalFilters(new ...)`로 등록하면서 DI 기대

```typescript
// ❌ httpAdapterHost가 주입되지 않아 첫 예외에서 filter 자체가 TypeError로 죽는다
app.useGlobalFilters(new ProblemDetailsFilter());
```

`APP_FILTER` provider 방식 사용.

### 4. 에러 응답에 stack trace 포함

```typescript
// ❌ production에서 stack 노출
return { error: exception.stack };
```

보안 사고. stack은 로그에만, 응답에는 절대 포함하지 마라.

### 5. Filter끼리 exception 주고받기

```typescript
// ❌ 공식 경고: exceptions cannot be passed from filter to filter
@Catch(HttpException)
export class HttpExceptionFilter {
  catch(exception: HttpException) {
    throw new InternalServerErrorException(); // 다른 filter가 잡지 못함
  }
}
```

상속(`extends BaseExceptionFilter`)으로 해결한다.

### 6. `HttpException`이 아닌 일반 Error를 Service에서 던짐

```typescript
// ⚠️ 주의: 이것도 동작하지만 정보가 부족
throw new Error('User not found');
```

Nest의 기본 filter는 이를 500으로 매핑한다. 올바른 status code를 원하면 `AppError` 계열(`NotFoundError` 등)이나 `HttpException` 계열을 써라.

## Related

- [../error-handling.md](../error-handling.md) — Framework-agnostic 에러 분류, `AppError` 계층, Centralized Error Handling 패턴
- [../api-design.md](../api-design.md#3-rfc-9457--problem-details-for-http-apis) — RFC 9457 Problem Details 정의
- [../observability.md](../observability.md) — Pino logging, Sentry 원칙
- [./validation.md](./validation.md) — `ValidationPipe` 에러 생성
- [./request-lifecycle.md](./request-lifecycle.md#exception-filters) — filter 실행 순서 (local → global)
- [./observability.md](./observability.md) — `nestjs-pino` 설정
- [../fastify/error-handling.md](../fastify/error-handling.md) — Fastify `setErrorHandler` 비교

## References (공식 문서)

- [NestJS Docs — Exception Filters](https://docs.nestjs.com/exception-filters) — `HttpException`, built-in 예외 전체 목록, `@Catch`, `ExceptionFilter`, `ArgumentsHost`, `HttpAdapterHost`, catch-all filter, filter 순서 경고, `APP_FILTER`, `BaseExceptionFilter`, `IntrinsicException` 로깅 정책
- [RFC 9457 — Problem Details for HTTP APIs](https://datatracker.ietf.org/doc/html/rfc9457) — `type`, `title`, `status`, `detail`, `instance` 필드, `application/problem+json` content type
- [Node.js Error.cause](https://nodejs.org/en/blog/release/v16.9.0/#error-cause) — `cause` 옵션 표준
- [Sentry — NestJS Guide](https://docs.sentry.io/platforms/javascript/guides/nestjs/) — `@sentry/nestjs` 통합 (버전별 공식 문서 확인)
