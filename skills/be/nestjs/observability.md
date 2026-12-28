# NestJS Observability

> 이 파일은 **NestJS** 전용 구현을 다룬다. NestJS 11에서 다른 점은 해당 위치에 표시한다.

## 목차

1. [Logging: `nestjs-pino` 설정](#logging-nestjs-pino-설정)
2. [Logger 사용 패턴](#logger-사용-패턴)
3. [Request ID 전파 & Auto request/response logging](#request-id-전파--auto-requestresponse-logging)
4. [민감정보 Redact](#민감정보-redact)
5. [Health Check: `@nestjs/terminus`](#nestjsterminus-health-check)
6. [Custom Health Indicator](#custom-health-indicator)
7. [Metrics (Prometheus)](#metrics-prometheus)
8. [Distributed Tracing (OpenTelemetry)](#distributed-tracing-opentelemetry)
9. [Sentry 통합](#sentry-통합)
10. [안티패턴](#안티패턴)
11. [Related](#related)
12. [References](#references-공식-문서)

> **Pino 로깅 원칙, structured logging, 로그 레벨, redaction 정책, metric/trace 3대 축**은 [../observability.md](../observability.md)에 정식 정의가 있다.
> 이 파일은 NestJS 통합 구현에 집중한다.

## Logging: `nestjs-pino` 설정

공식 `@nestjs/common`의 `Logger`는 단순 console logger이며 production에 부족하다. `nestjs-pino`가 사실상 표준이다.

설치:

```bash
npm i nestjs-pino pino pino-http
npm i -D pino-pretty  # dev 전용
```

### `main.ts` 부트스트랩

```typescript
// main.ts
import { Logger } from 'nestjs-pino';

const app = await NestFactory.create(AppModule, {
  bufferLogs: true, // ← Nest 초기 로그를 buffer 해두었다가 useLogger 이후 flush
});
app.useLogger(app.get(Logger)); // ← NestFactory의 기본 Logger를 nestjs-pino로 교체
app.enableShutdownHooks(undefined, { useProcessExit: true });
```

> `main.ts` 전체와 종료 옵션 설명은 [./lifecycle-shutdown.md](./lifecycle-shutdown.md#enableshutdownhooks--필수-opt-in)에 있다.

### `LoggerModule.forRootAsync`

`ConfigService`로부터 환경 변수를 주입받는 비동기 설정:

```typescript
// src/core/logger/logger.module.ts
import { Module } from '@nestjs/common';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { LoggerModule as PinoLoggerModule } from 'nestjs-pino';
import { randomUUID } from 'node:crypto';
import type { IncomingMessage } from 'node:http';
import { stdSerializers } from 'pino';
import { REDACT_PATHS } from './redact';
import { logMethod, serializeError, serializeRequest } from './serializers';

const REQUEST_ID = /^[\w-]{1,64}$/;

@Module({
  imports: [
    PinoLoggerModule.forRootAsync({
      imports: [ConfigModule],
      inject: [ConfigService],
      useFactory: (config: ConfigService) => ({
        pinoHttp: {
          level: config.get<string>('LOG_LEVEL') ?? 'info',
          // Dev: pino-pretty, Prod: raw JSON
          transport:
            config.get<string>('NODE_ENV') !== 'production'
              ? { target: 'pino-pretty', options: { singleLine: true } }
              : undefined,
          // Request id 전파
          genReqId: (req: IncomingMessage) => {
            // 헤더는 클라이언트가 마음대로 보낼 수 있으므로 형식이 맞을 때만 쓴다
            const fromHeader = req.headers['x-request-id'];
            return typeof fromHeader === 'string' && REQUEST_ID.test(fromHeader)
              ? fromHeader
              : randomUUID();
          },
          quietReqLogger: true, // 앱 로그에는 req 전체 대신 reqId만 붙인다
          customLogLevel: (_req, res, err) => {
            if (err || res.statusCode >= 500) return 'error';
            if (res.statusCode >= 400) return 'warn';
            return 'info';
          },
          // 민감정보 제거 — 정의는 아래 「민감정보 Redact」
          redact: { paths: REDACT_PATHS, censor: '[REDACTED]' },
          wrapSerializers: false, // 아래 serializer가 원본 req/err를 받게 한다
          serializers: { req: serializeRequest, res: stdSerializers.res, err: serializeError },
          hooks: { logMethod },
        },
      }),
    }),
  ],
})
export class LoggerModule {}
```

**중요 필드 (공식 `pino-http` API 참조)**:

- `genReqId`: 헤더 `x-request-id`가 유효하면 그대로 쓰고, 아니면 새로 만든다.
- `customLogLevel`: 4xx는 warn, 5xx는 error.
- `wrapSerializers: false`이면 `req`·`res`·`err` serializer를 셋 다 지정한다. 빠진 것은 원본 객체가 그대로 직렬화된다.

> **Fastify adapter**: Fastify가 요청 ID를 먼저 정하므로 `pinoHttp.genReqId`는 쓰이지 않는다. `new FastifyAdapter({ genReqId })`에 같은 함수를 넘긴다.

## Logger 사용 패턴

### 1. `Logger` (NestJS 표준 인터페이스)

```typescript
import { Logger } from '@nestjs/common';

@Injectable()
export class CatsService {
  private readonly logger = new Logger(CatsService.name);

  async findAll(): Promise<Cat[]> {
    this.logger.log('Fetching all cats');
    return this.repo.findAll();
  }
}
```

`nestjs-pino`가 `useLogger`로 교체되면 이 `Logger`도 내부적으로 pino를 쓴다. 기존 코드 변경 없이 동작한다.

### 2. `PinoLogger` (pino 네이티브 API)

```typescript
import { PinoLogger, InjectPinoLogger } from 'nestjs-pino';

@Injectable()
export class OrdersService {
  constructor(
    @InjectPinoLogger(OrdersService.name)
    private readonly logger: PinoLogger,
  ) {}

  async createOrder(userId: string, amount: number): Promise<Order> {
    this.logger.info({ userId, amount }, 'Creating order');
    try {
      return await this.repo.create({ userId, amount });
    } catch (error) {
      this.logger.error({ err: error, userId, amount }, 'Failed to create order');
      throw error;
    }
  }
}
```

`PinoLogger`는 pino의 full API(trace/debug/info/warn/error/fatal)를 제공한다. `err` 필드에 원본 Error를 넣으면 stack trace가 자동 포함된다.

> **언제 어느 것을 쓸까**:
> - 기존 NestJS 코드는 `Logger`를 유지 (일관성)
> - 새 코드 또는 pino의 structured field를 적극 사용할 곳은 `PinoLogger`

## Request ID 전파 & Auto request/response logging

`nestjs-pino`(정확히는 `pino-http`)는 **자동으로** 모든 요청/응답을 로깅한다. 추가 설정 불필요.

```
{
  "level": 30,
  "time": 1712680000123,
  "reqId": "01HV8...",
  "req": {
    "id": "01HV8...",
    "method": "POST",
    "url": "/api/orders",
    "headers": { ... (redacted) },
    "remoteAddress": "10.0.0.5"
  },
  "res": { "statusCode": 201 },
  "responseTime": 47,
  "msg": "request completed"
}
```

또한 **AsyncLocalStorage** 기반으로 request context가 자동 바인딩되어, 서비스 내부의 모든 로그에도 `reqId`가 자동 포함된다 (공식 README 인용: *"to bind request data to the logs automatically from any service on any application layer without passing request context"*).

## 민감정보 Redact

두 겹으로 막는다. **redact**는 정해진 경로의 필드를 가리고, **serializer**는 문자열 안에 섞인 값(URL 쿼리스트링, DB 오류 메시지)을 뺀다.

### 1. redact 경로 (한 곳에만 정의)

```typescript
// src/core/logger/redact.ts
const SENSITIVE_KEYS = [
  'password', 'passwordConfirm', 'oldPassword', 'newPassword',
  'token', 'accessToken', 'refreshToken', 'secret',
  'cardNumber', 'cvv', 'ssn',
];

export const REDACT_PATHS = [
  'req.headers.authorization',
  'req.headers["proxy-authorization"]',
  'req.headers.cookie',
  'req.headers["x-api-key"]',
  'req.headers.referer', // 이전 페이지 URL의 쿼리스트링
  'res.headers["set-cookie"]',
  'res.headers.location', // redirect URL의 쿼리스트링
  // logger.info({ token }), logger.info({ user })처럼 직접 남긴 필드. *는 한 단계만 내려간다
  ...SENSITIVE_KEYS.flatMap((key) => [key, `*.${key}`]),
];
```

`pino-http`는 요청 body를 기본으로 남기지 않으므로 `req.body.*` 경로는 필요 없다. body를 통째로 로그에 넣지 않는다.

### 2. serializer

`DrizzleQueryError.message`에는 `params: …`로 바인딩 값이, PostgreSQL 오류의 `detail`에는 `Key (email)=(…)`로 컬럼 값이 들어 있다. 표준 `err` serializer는 `cause`의 메시지와 모든 속성을 복사하므로 그대로 쓰면 비밀번호 해시와 이메일이 로그에 남는다. 그래서 남길 필드를 골라 적는다.

```typescript
// src/core/logger/serializers.ts
import type { IncomingMessage } from 'node:http';
import { DrizzleQueryError } from 'drizzle-orm';
import { DatabaseError } from 'pg';
import { stdSerializers, type LoggerOptions } from 'pino';

const MAX_DEPTH = 5;

function safeErrorMessage(error: Error): string {
  if (error instanceof DrizzleQueryError) return 'Database query failed';
  if (error instanceof DatabaseError) return `PostgreSQL error ${error.code ?? 'unknown'}`;
  return error.message.replace(/(\/[^\s?]*)\?\S*/g, '$1'); // "Cannot GET /x?token=…"
}

export function serializeError(error: unknown, depth = 0): unknown {
  if (!(error instanceof Error)) {
    return { type: 'NonError', message: typeof error === 'string' ? error : typeof error };
  }
  // stack의 첫 부분은 message를 되풀이하므로 호출 위치만 남긴다
  const frames = error.stack?.indexOf('\n    at ') ?? -1;
  return {
    type: error.constructor.name,
    message: safeErrorMessage(error),
    stack: frames >= 0 ? error.stack?.slice(frames + 1) : undefined,
    code: 'code' in error ? error.code : undefined,
    ...(error instanceof DrizzleQueryError && { query: error.query }), // 값 자리는 $1, $2
    ...(error instanceof DatabaseError && { table: error.table, constraint: error.constraint }),
    ...(depth < MAX_DEPTH && {
      errors: error instanceof AggregateError
        ? error.errors.map((e) => serializeError(e, depth + 1))
        : undefined,
      cause: error.cause === undefined ? undefined : serializeError(error.cause, depth + 1),
    }),
  };
}

export function serializeRequest(req: IncomingMessage) {
  // 표준 serializer의 query·params는 버리고 url에서도 쿼리스트링을 뺀다
  const { id, method, url, headers, remoteAddress } = stdSerializers.req(req);
  return { id, method, url: url.split('?')[0], headers, remoteAddress };
}

// 메시지 없이 logger.error(err)나 logger.error({ err })를 부르면 pino가 err.message를 msg에 복사한다
export const logMethod: NonNullable<LoggerOptions['hooks']>['logMethod'] = function (args, method) {
  const [first, message] = args as [unknown, unknown?];
  const error =
    first instanceof Error ? first : (first as { err?: unknown } | null | undefined)?.err;
  if (error instanceof Error && message === undefined) {
    const fields = first instanceof Error ? { err: first } : (first as object);
    method.apply(this, [fields, safeErrorMessage(error)]);
    return;
  }
  method.apply(this, args);
};
```

`err`가 아닌 키(`{ error }`)로 넘기거나 `error.message`를 직접 문자열로 이어 붙이면 serializer를 거치지 않는다. 항상 `{ err: error }`로 넘긴다.

> **PII 제거 원칙**은 [../observability.md#2-structured-logging-pino](../observability.md#2-structured-logging-pino)에서 자세히 다룬다. GDPR/CCPA 준수를 위해 이메일, 전화번호, 주민번호 등도 redact 대상이다.

## `@nestjs/terminus` Health Check

공식 recipe: `@nestjs/terminus`. Kubernetes readiness/liveness probe에 사용.

```bash
npm i @nestjs/terminus
```

### 기본 설정

```typescript
// src/core/health/health.module.ts
@Module({
  imports: [
    // SIGTERM 후 ready를 503으로 바꾸고 이만큼 기다린 뒤 HTTP 서버를 닫는다
    TerminusModule.forRoot({ gracefulShutdownTimeoutMs: 5_000 }),
  ],
  controllers: [HealthController],
  providers: [DatabaseHealthIndicator, RedisHealthIndicator],
})
export class HealthModule {}
```

### HealthController — readiness + liveness 분리

```typescript
// src/core/health/health.controller.ts
import { Controller, Get } from '@nestjs/common';
import { HealthCheck, HealthCheckService } from '@nestjs/terminus';
import { SkipThrottle } from '@nestjs/throttler';
import { Public } from '../../common/auth/auth-user';
import { DatabaseHealthIndicator } from './indicators/database.indicator';
import { RedisHealthIndicator } from './indicators/redis.indicator';

@SkipThrottle({ default: true, account: true }) // 이름은 ThrottlerModule 설정과 같게
@Controller('health')
export class HealthController {
  constructor(
    private readonly health: HealthCheckService,
    private readonly database: DatabaseHealthIndicator,
    private readonly redis: RedisHealthIndicator,
  ) {}

  // "프로세스가 응답하는가"만 본다. health.check([])는 종료 중에 503이 되므로 쓰지 않는다
  @Public()
  @Get('live')
  live(): { status: 'ok' } {
    return { status: 'ok' };
  }

  // "트래픽 받을 준비가 되었는가" — 의존성이 실패하거나 종료 중이면 503
  @Public()
  @Get('ready')
  @HealthCheck()
  ready() {
    return this.health.check([
      () => this.database.isHealthy('database'),
      () => this.redis.isHealthy('redis'),
    ]);
  }
}
```

> 종료 중 503은 [`enableShutdownHooks()`](./lifecycle-shutdown.md#enableshutdownhooks--필수-opt-in)를 불러야 동작한다. `HealthCheckResult`의 `status`는 `'ok' | 'error' | 'shutting_down' | 'degraded'` 중 하나다(`@nestjs/terminus` 11에는 `'degraded'`가 없다).
>
> `@Public()`과 `@SkipThrottle()`은 [./security.md](./security.md#전역-jwtauthguard와-rolesguard)의 전역 guard에서 제외하는 표시다. 빠뜨리면 probe가 401·429를 받아 Pod가 재시작되거나 트래픽에서 빠진다. 전역 guard가 없으면 뺀다.

## Custom Health Indicator

### Drizzle DB Indicator

```typescript
// src/core/health/indicators/database.indicator.ts
import { Inject, Injectable, Logger } from '@nestjs/common';
import { HealthIndicatorService } from '@nestjs/terminus';
import { sql } from 'drizzle-orm';
import { DATABASE_CONNECTION } from '../../database/database.tokens';
import type { Database } from '../../database/database.types';

@Injectable()
export class DatabaseHealthIndicator {
  private readonly logger = new Logger(DatabaseHealthIndicator.name);

  constructor(
    private readonly indicatorService: HealthIndicatorService,
    @Inject(DATABASE_CONNECTION) private readonly db: Database,
  ) {}

  isHealthy(key: string) {
    return this.indicatorService
      .check(key)
      .attempt(async () => {
        try {
          await this.db.execute(sql`SELECT 1`);
        } catch (error) {
          this.logger.warn({ err: error }, 'Database ping failed');
          throw new Error('unreachable'); // 응답에 실리므로 호스트명 같은 원래 메시지는 로그에만
        }
      })
      .withTimeout(1_000); // 응답 없는 DB 때문에 probe가 매달리지 않게 한다
  }
}
```

> **Note**: `.attempt()`와 `.withTimeout()`은 `@nestjs/terminus` 11에 없다. 최신 terminus는 NestJS 11도 지원하므로 새로 설치한다면 최신을 쓴다. terminus 11이 이미 설치돼 있으면 `const indicator = this.indicatorService.check(key)` 뒤에 `try/catch`로 `indicator.up()`과 `indicator.down({ message: 'unreachable' })`을 돌려준다. `HealthIndicator` 상속과 `HealthCheckError`는 제거되었으므로 쓰지 않는다.

### Redis Indicator

`RedisHealthIndicator`는 `@Inject(REDIS_CLIENT) private readonly redis: Redis`를 주입받고 확인하는 줄만 다르다:

```typescript
// src/core/health/indicators/redis.indicator.ts — 나머지는 DatabaseHealthIndicator와 같다
await this.redis.ping();
```

`.withTimeout()`을 빼지 않는다. 연결이 끊긴 ioredis는 명령을 쌓아 두고 기다리므로 `ping()`이 바로 실패하지 않는다.

### Built-in Indicators

공식 문서에서 제공하는 built-in indicator:

- `FetchHealthIndicator` — 외부 HTTP 엔드포인트 ping, 추가 패키지 불필요 (`@nestjs/terminus` 11은 `@nestjs/axios`가 필요한 `HttpHealthIndicator`)
- `TypeOrmHealthIndicator`, `MongooseHealthIndicator`, `SequelizeHealthIndicator`, `MikroOrmHealthIndicator`, `PrismaHealthIndicator`
- `MemoryHealthIndicator`: `checkHeap`, `checkRSS`
- `DiskHealthIndicator`: `checkStorage`
- `MicroserviceHealthIndicator`, `GRPCHealthIndicator`

## Metrics (Prometheus)

NestJS에는 공식 Prometheus integration이 없다. Community 패키지(`@willsoto/nestjs-prometheus` 등)는 관리 상태와 버전 호환성을 확인하고 쓴다. 아래는 `@prometheus-io/client`(`prom-client`의 후속)를 직접 쓴다. 원칙은 [../observability.md#3-metrics-prometheus](../observability.md#3-metrics-prometheus)에서 다룬다.

```typescript
// src/core/metrics/metrics.service.ts
import { Injectable } from '@nestjs/common';
import { collectDefaultMetrics, Counter, Histogram, Registry } from '@prometheus-io/client';

const labelNames = ['method', 'route', 'status'] as const;

@Injectable()
export class MetricsService {
  // 전역 register 대신 앱마다 registry를 둔다. 테스트에서 앱을 여러 번 만들어도 중복 등록 오류가 없다
  readonly registry = new Registry();

  readonly httpRequests = new Counter({
    name: 'http_requests_total',
    help: 'Total HTTP requests',
    labelNames,
    registers: [this.registry],
  });

  readonly httpDuration = new Histogram({
    name: 'http_request_duration_seconds',
    help: 'HTTP request duration',
    labelNames,
    buckets: [0.01, 0.05, 0.1, 0.5, 1, 2, 5],
    registers: [this.registry],
  });

  constructor() {
    collectDefaultMetrics({ register: this.registry });
  }
}
```

```typescript
// src/core/metrics/metrics.module.ts
@Global()
@Module({
  controllers: [MetricsController],
  providers: [MetricsService],
  exports: [MetricsService],
})
export class MetricsModule implements NestModule {
  configure(consumer: MiddlewareConsumer): void {
    consumer.apply(HttpMetricsMiddleware).forRoutes('{*splat}');
  }
}
```

값은 middleware에서 기록한다. interceptor는 guard가 거절한 요청(401·403)과 없는 경로(404)를 보지 못한다.

```typescript
// src/core/metrics/http-metrics.middleware.ts (Express adapter)
import { Injectable, NestMiddleware } from '@nestjs/common';
import type { NextFunction, Request, Response } from 'express';
import { MetricsService } from './metrics.service';

@Injectable()
export class HttpMetricsMiddleware implements NestMiddleware {
  constructor(private readonly metrics: MetricsService) {}

  use(req: Request, res: Response, next: NextFunction): void {
    const start = performance.now();
    res.once('finish', () => {
      const labels = {
        method: req.method,
        // 실제 URL이 아니라 '/orders/:id' 같은 경로 패턴. URL을 넣으면 시계열이 끝없이 늘어난다
        route: req.route?.path ?? 'unmatched',
        status: String(res.statusCode),
      };
      this.metrics.httpRequests.inc(labels);
      this.metrics.httpDuration.observe(labels, (performance.now() - start) / 1000);
    });
    next();
  }
}
```

`/metrics` 엔드포인트는 controller로 노출:

```typescript
// src/core/metrics/metrics.controller.ts
import { Controller, Get, Header } from '@nestjs/common';
import { Registry } from '@prometheus-io/client';
import { MetricsService } from './metrics.service';

@Controller('metrics')
export class MetricsController {
  constructor(private readonly metrics: MetricsService) {}

  @Get()
  @Header('Content-Type', Registry.PROMETHEUS_CONTENT_TYPE)
  getMetrics(): Promise<string> {
    return this.metrics.registry.metrics();
  }
}
```

> **주의**: `/metrics`는 공개되면 민감한 운영 정보가 노출될 수 있다. internal network 또는 인증 뒤에 두어라. 전역 `JwtAuthGuard`가 있으면 Prometheus가 401을 받는데, `@Public()`만 붙여 풀지 않는다. 외부에 열지 않은 별도 포트로 내보내거나, ingress에서 이 경로를 막은 뒤에 푼다.

## Distributed Tracing (OpenTelemetry)

### 기본 setup

```bash
npm i @opentelemetry/api \
  @opentelemetry/sdk-node \
  @opentelemetry/auto-instrumentations-node \
  @opentelemetry/exporter-trace-otlp-http
```

```typescript
// src/instrumentation.ts
import { NodeSDK } from '@opentelemetry/sdk-node';
import { getNodeAutoInstrumentations } from '@opentelemetry/auto-instrumentations-node';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-http';

export const sdk = new NodeSDK({
  serviceName: 'api',
  // OTEL_EXPORTER_OTLP_ENDPOINT(기본 http://localhost:4318)에 /v1/traces를 붙여 보낸다.
  // url을 직접 넘기면 경로가 붙지 않아 전송이 실패한다
  traceExporter: new OTLPTraceExporter(),
  instrumentations: [getNodeAutoInstrumentations()],
});

sdk.start();
```

앱 코드보다 먼저 로드되도록 실행 명령에 넣는다. `@nestjs/*`는 ESM이라(NestJS 11까지는 CommonJS) 앱을 CommonJS로 빌드해도 로더 플래그가 있어야 경로별 span(`GET /orders/:id`)이 생긴다:

```bash
# CommonJS 빌드
node --experimental-loader=@opentelemetry/instrumentation/hook.mjs --require ./dist/instrumentation.js dist/main.js
# ESM 빌드
node --experimental-loader=@opentelemetry/instrumentation/hook.mjs --import ./dist/instrumentation.js dist/main.js
# NestJS 11 (CommonJS)
node --require ./dist/instrumentation.js dist/main.js
```

남은 span은 종료 hook에서 내보낸다. `process.on('SIGTERM')`을 따로 달면 아직 처리 중인 요청의 span이 빠진다:

```typescript
// src/core/tracing/tracing-shutdown.service.ts
// @Global() 모듈의 providers에 등록한다. 루트 모듈에 두면 worker보다 먼저 끝나 job span이 빠진다
import { Injectable, OnApplicationShutdown } from '@nestjs/common';
import { sdk } from '../../instrumentation';

@Injectable()
export class TracingShutdownService implements OnApplicationShutdown {
  async onApplicationShutdown(): Promise<void> {
    await sdk.shutdown();
  }
}
```

> **주의**: `@opentelemetry/instrumentation-nestjs-core`(controller·handler span)는 NestJS 새 메이저 지원이 늦다. 지원 범위 밖이면 오류 없이 그 span만 빠지고 HTTP·Express·pg span은 나온다. README의 지원 버전을 확인한다. OpenTelemetry JS SDK API는 버전업이 잦으므로 설치한 버전의 공식 문서를 확인하라.

## Sentry 통합

공식 SDK `@sentry/nestjs`를 쓴다. 원칙(5xx만 전송, PII scrub, source map)은 [../observability.md#5-error-tracking-sentry](../observability.md#5-error-tracking-sentry)에 정식 정의가 있다.

```typescript
// src/instrument.ts
import * as Sentry from '@sentry/nestjs';
import { nodeProfilingIntegration } from '@sentry/profiling-node';

Sentry.init({
  dsn: process.env.SENTRY_DSN,
  environment: process.env.NODE_ENV,
  tracesSampleRate: 0.1,
  profileSessionSampleRate: 0.1,
  profileLifecycle: 'trace', // sampling된 trace가 도는 동안만 프로파일링
  integrations: [nodeProfilingIntegration()],
  // 무엇을 보낼지 명시한다. 기본값에 맡기면 SDK를 올릴 때 수집 범위가 바뀔 수 있다
  dataCollection: {
    userInfo: false,
    cookies: false,
    httpHeaders: {
      request: { deny: ['authorization', 'cookie', 'x-api-key', 'referer'] },
      response: false,
    },
    httpBodies: [],
    urlQueryParams: false,
    databaseQueryData: false,
    queues: false,
    stackFrameVariables: false,
  },
  beforeSend(event) {
    for (const exception of event.exception?.values ?? []) {
      if (exception.value) exception.value = scrubDbValues(exception.value);
    }
    return event;
  },
});

// DB 오류 메시지에 섞인 바인딩 값 제거. dataCollection은 예외 메시지를 거르지 않는다
function scrubDbValues(message: string): string {
  return message
    .replace(/\nparams:[\s\S]*$/, '') // DrizzleQueryError
    .replace(/(invalid input [^:]*: )[\s\S]*/, '$1[REDACTED]'); // PostgreSQL 22P02
}
```

```typescript
// main.ts의 첫 줄 — 다른 import보다 먼저. ESM 빌드는 대신 node --import ./dist/instrument.js dist/main.js
import './instrument';
import { NestFactory } from '@nestjs/core';
// ...
```

```typescript
// src/app.module.ts
import { SentryModule } from '@sentry/nestjs/setup';

@Module({ imports: [SentryModule.forRoot() /* , ... */] })
export class AppModule {}
```

보고는 exception filter가 status를 보고 5xx만 한다. `beforeSend`에서 status로 거르려 하면 `event.contexts.response`가 채워지지 않아 4xx가 그대로 나간다. filter 코드는 [./error-handling.md](./error-handling.md#sentry-통합) 참조.

> **OpenTelemetry와 함께 쓸 때**: 위 `NodeSDK`가 trace를 맡으므로 Sentry에서는 `tracesSampleRate`를 빼고 `integrations: [Sentry.openTelemetryIntegration()]`을 쓴다. 두 SDK가 각자 trace를 만들면 span이 중복된다.

## 안티패턴

### 1. `console.log` 사용

```typescript
// ❌
console.log('user created', userId);
```

Pino를 써라. 구조화되지 않은 로그는 분석하기 어렵다.

### 2. Error 객체를 string으로 변환

```typescript
// ❌ stack trace 소실
this.logger.error(`error: ${error.message}`);
```

```typescript
// ✅ err 필드에 그대로 — pino가 자동으로 stack 포함
this.logger.error({ err: error }, 'Request failed');
```

### 3. Health check에서 무거운 연산

```typescript
// ❌ full DB scan
@Get('ready')
async ready() {
  return { count: await this.db.$count(users) };
}
```

probe는 1초 이내에 끝나야 한다. `SELECT 1` 정도만 써라.

### 4. Liveness 체크에 외부 의존성 포함

```typescript
// ❌ DB down → Pod restart loop
@Get('live')
async live() {
  return this.health.check([() => this.database.isHealthy('db')]);
}
```

DB down은 readiness만 실패하게 해서 **트래픽만 끊고 Pod는 유지**해야 한다. 그래야 DB 복구 시 자동 복귀한다.

### 5. 민감정보 redact 누락

```typescript
// ❌ Authorization 헤더가 그대로 로그에 찍힘
LoggerModule.forRoot({ pinoHttp: { level: 'debug' } })
```

위 [`REDACT_PATHS`와 serializer](#민감정보-redact)를 함께 적용한다. redact만 걸면 DB 오류 메시지와 URL 쿼리스트링의 값은 그대로 남는다.

### 6. Metrics endpoint 공개 노출

`/metrics`를 인증 없이 public에 노출하지 않는다. Internal network + auth 필요.

## Related

- [../observability.md](../observability.md) — 3대 축(Logs/Metrics/Traces), Pino 원칙, Sentry 원칙, OpenTelemetry 기본, Prometheus
- [./error-handling.md](./error-handling.md#logging-통합-pino) — Filter에서 pino 사용
- [./lifecycle-shutdown.md](./lifecycle-shutdown.md) — `enableShutdownHooks`와 Terminus 연동
- [./drizzle-integration.md](./drizzle-integration.md) — DB health indicator와 연결
- [../resilience.md#health-check-패턴](../resilience.md#health-check-패턴) — readiness vs liveness 설계 원칙
- [../fastify/observability.md](../fastify/observability.md) — Fastify 네이티브 pino 비교

## References (공식 문서)

- [NestJS Docs — Health checks (Terminus)](https://docs.nestjs.com/reliability/terminus) — `TerminusModule`, `HealthCheckService`, built-in indicator 목록, `HealthCheckResult` 인터페이스, shutdown hook 연동
- [NestJS Docs — OpenTelemetry](https://docs.nestjs.com/observability/opentelemetry) — 실행 플래그(CommonJS/ESM), 계측 범위
- [NestJS Docs — Logger](https://docs.nestjs.com/application/logger) — 기본 `Logger`, `useLogger`, `bufferLogs`
- [nestjs-pino (GitHub)](https://github.com/iamolegga/nestjs-pino) — `LoggerModule`, `PinoLogger`, `pinoHttp` 옵션
- [pino-http](https://github.com/pinojs/pino-http) — `genReqId`, `customLogLevel`, `redact`, `serializers`
- [pino Options](https://github.com/pinojs/pino/blob/main/docs/api.md#options) — 전체 옵션
- [OpenTelemetry JS — Getting Started](https://opentelemetry.io/docs/languages/js/getting-started/nodejs/) — auto-instrumentation, OTLP exporter
- [Sentry — NestJS Guide](https://docs.sentry.io/platforms/javascript/guides/nestjs/) — `@sentry/nestjs` 버전별 설정
