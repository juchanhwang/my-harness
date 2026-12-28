# Fastify Observability

> 이 파일은 **Fastify 5** (5.12.10 이상) 전용 구현을 다룬다.
> Framework-agnostic observability 원칙(3 pillars, Pino 로그 레벨 가이드, RED metrics, OpenTelemetry 이론, Sentry 원칙)은 [../observability.md](../observability.md)를 참조하라.

## 목차

1. [Fastify + Pino 설정](#fastify--pino-설정)
2. [Request-scoped logger](#request-scoped-logger)
3. [fastify-metrics](#fastify-metrics)
4. [OpenTelemetry Fastify instrumentation](#opentelemetry-fastify-instrumentation)
5. [Sentry plugin](#sentry-plugin)
6. [Health Check Routes](#health-check-routes)
7. [Related](#related)

## Fastify + Pino 설정

Fastify는 **Pino를 기본 logger로 통합**하고 있어 별도 설정 없이 structured logging이 가능하다. 다만 기본 요청 로그는 URL을 쿼리스트링까지 남기므로 serializer를 바꾼다.

```typescript
// config/logger.ts
import { randomUUID } from 'node:crypto';
import type { IncomingMessage } from 'node:http';
import type { FastifyRequest, FastifyServerOptions } from 'fastify';
import { serializeError } from '../lib/serialize-error.js';

export function loggerOptions(options: { level: string; pretty: boolean }): FastifyServerOptions['logger'] {
  return {
    level: options.level,
    // 프로덕션: JSON 출력 (ELK, Datadog 등에서 파싱)
    // 개발: pino-pretty로 가독성 확보
    transport: options.pretty
      ? { target: 'pino-pretty', options: { colorize: true, translateTime: 'HH:MM:ss.l', ignore: 'pid,hostname' } }
      : undefined,
    serializers: {
      // ?token=… 이 로그에 쌓이지 않게 경로만 남긴다
      req: (request: FastifyRequest) => ({
        method: request.method,
        path: request.url.split('?', 1)[0],
        route: request.routeOptions?.url,
        remoteAddress: request.ip,
      }),
      err: serializeError, // DB 오류에 든 바인딩 값을 뺀다
    },
    // 코드에서 직접 남긴 객체의 민감 정보 마스킹. `*.password`는 한 단계 아래까지만 잡는다
    redact: {
      paths: [
        'password', '*.password',
        'token', '*.token', '*.accessToken', '*.refreshToken',
        '*.cardNumber',
        'headers.authorization', 'headers.cookie',
        '*.headers.authorization', '*.headers.cookie',
      ],
      censor: '[REDACTED]',
    },
  };
}

// 앞단이 붙인 ID를 이어받되 형식을 확인한다. 그대로 쓰면 아무 문자열이나 로그와 응답에 들어간다
export function genReqId(req: IncomingMessage): string {
  const id = req.headers['x-request-id'];
  return typeof id === 'string' && /^[\w-]{8,64}$/.test(id) ? id : randomUUID();
}
```

핵심:
* **`logger` 옵션** — Pino 인스턴스를 자동 생성하고 `fastify.log`로 노출
* **`genReqId`** — 각 요청에 고유 ID 부여, 모든 로그에 `reqId` 필드로 자동 포함
* **`redact`** — 이름을 적은 경로만 가린다. 요청 body를 통째로 로그에 남기지 않는 것이 먼저다
* **`transport`** — 개발 환경에서만 `pino-pretty`로 예쁘게 출력

> **Pino 로그 레벨 가이드**(fatal/error/warn/info/debug/trace), **구조화 로깅 원칙**, **`serializeError`**는 [../observability.md](../observability.md#2-structured-logging-pino)에 정식 정의가 있다.

## Request-scoped logger

Fastify는 요청마다 `request.log`로 **`reqId`가 포함된 child logger**를 제공한다. Service 계층으로 logger를 전달하여 request context를 유지한다.

```typescript
// Handler에서 logger 전달
export async function cancelOrder(request: FastifyRequest<{ Params: { id: number } }>) {
  const order = await request.server.orderService.cancel(
    request.params.id,
    Number(request.user.sub),
    request.log,  // request-scoped logger (reqId 포함)
  );
  return { data: order };
}
```

```typescript
// Service에서 request context 유지
import type { FastifyBaseLogger } from 'fastify'; // 타입만 가져온다. request.log는 pino.Logger 타입이 아니다

class OrderService {
  async cancel(orderId: number, userId: number, logger: FastifyBaseLogger) {
    const log = logger.child({ service: 'OrderService', method: 'cancel' });
    log.info({ orderId, userId }, 'Cancelling order');

    // ... 비즈니스 로직 ...
  }
}
```

이렇게 하면 `OrderService.cancel` 내부에서 찍히는 모든 로그에 `reqId`, `service`, `method`가 자동으로 포함된다.

## fastify-metrics

`fastify-metrics` plugin은 `@prometheus-io/client` 기반으로 Prometheus 호환 메트릭을 자동 수집한다. `/metrics`는 기본이 무인증이고 라우트 이름과 트래픽 규모를 드러내므로, 공개 포트가 아닌 내부 포트로 연다.

```typescript
// plugins/metrics.ts
import Fastify from 'fastify';
import fp from 'fastify-plugin';
import fastifyMetrics from 'fastify-metrics';

export default fp<{ metricsPort: number }>(async function metricsPlugin(fastify, { metricsPort }) {
  // CommonJS 패키지라 ESM(NodeNext)에서는 .default로 꺼내야 타입이 맞는다
  await fastify.register(fastifyMetrics.default, {
    endpoint: null, // 공개 포트에는 열지 않는다
    defaultMetrics: { enabled: true },
    routeMetrics: {
      enabled: { histogram: true, summary: false }, // summary는 인스턴스끼리 합산할 수 없다
      overrides: {
        histogram: {
          name: 'http_request_duration_seconds',
          help: 'HTTP request duration in seconds',
          buckets: [0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
        },
      },
    },
  });

  // Prometheus만 접근하는 포트. LB·Ingress에 연결하지 않는다
  const internal = Fastify();
  internal.get('/metrics', async (_request, reply) => {
    const { register } = fastify.metrics.client;
    return reply.type(register.contentType).send(await register.metrics());
  });
  fastify.addHook('onListen', async () => {
    await internal.listen({ host: '0.0.0.0', port: metricsPort });
  });
  fastify.addHook('onClose', () => internal.close());
}, { name: 'metrics-plugin' });
```

이 plugin은 자동으로 다음 메트릭을 수집한다:
* `http_request_duration_seconds` (histogram) — 경로/method/status별 응답 시간. 요청 수는 `http_request_duration_seconds_count`로 구한다
* Node.js 기본 메트릭 (GC, event loop lag, memory 등)

> **RED 메트릭 방법론**(Rate, Errors, Duration)과 **커스텀 비즈니스 메트릭 패턴**(Counter/Histogram/Gauge)은 [../observability.md](../observability.md#3-metrics-prometheus)에 정식 정의가 있다.

## OpenTelemetry Fastify instrumentation

HTTP request, DB query 등은 auto-instrumentation이 trace한다. Fastify용은 `auto-instrumentations-node`에서 빠졌으므로 `@fastify/otel`을 따로 넣는다.

```typescript
// tracing.ts — 앱 시작 전에 초기화
import { NodeSDK } from '@opentelemetry/sdk-node';
import { getNodeAutoInstrumentations } from '@opentelemetry/auto-instrumentations-node';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-http';
import { FastifyOtelInstrumentation } from '@fastify/otel';

const sdk = new NodeSDK({
  serviceName: 'api-server',
  // 주소는 OTEL_EXPORTER_OTLP_ENDPOINT에서 읽어 /v1/traces를 붙인다. url로 직접 넘기면 붙지 않는다
  traceExporter: new OTLPTraceExporter(),
  instrumentations: [
    getNodeAutoInstrumentations({
      '@opentelemetry/instrumentation-fs': { enabled: false }, // 파일 접근마다 span이 생긴다
    }),
    new FastifyOtelInstrumentation({ registerOnInitialization: true }),
  ],
});

sdk.start();
```

핵심: **`tracing.ts`를 애플리케이션보다 먼저 불러와야** instrumentation이 모듈을 래핑할 수 있다. ESM에서는 `import` 순서로 보장되지 않으므로 `node --import ./dist/tracing.js dist/server.js`로 실행한다. ESM으로만 배포된 라이브러리까지 계측하려면 loader hook도 필요하다([esm-support](https://github.com/open-telemetry/opentelemetry-js/blob/main/doc/esm-support.md)). span의 URL 속성에는 쿼리스트링이 남으므로 토큰을 쿼리로 받지 않는다.

> **OpenTelemetry 수동 span 추가**(`tracer.startActiveSpan`, `span.setAttribute`)와 **distributed tracing 개념**은 [../observability.md](../observability.md#4-tracing-opentelemetry)에 정식 정의가 있다.

## Sentry plugin

초기화는 별도 파일로 빼서 `node --import ./dist/instrument.js dist/server.js`로 먼저 불러온다. 오류는 `fastifyIntegration`이 자동으로 잡으므로 `onError` hook에서 `captureException`을 부르지 않는다.

```typescript
// instrument.ts
import * as Sentry from '@sentry/node';
import { httpStatusOf } from './errors/http-status.js';

Sentry.init({
  dsn: process.env.SENTRY_DSN,
  environment: process.env.NODE_ENV,
  tracesSampleRate: process.env.NODE_ENV === 'production' ? 0.1 : 1.0,
  // v11은 비워 두면 요청·응답 body, 사용자 정보, DB 바인딩 값, 지역 변수까지 수집한다
  dataCollection: {
    userInfo: false,
    cookies: false,
    httpHeaders: { request: { deny: ['authorization', 'cookie'] }, response: false },
    httpBodies: [],
    urlQueryParams: false,
    databaseQueryData: false,
    queues: false,
    stackFrameVariables: false,
  },
  integrations: [
    // 4xx는 보고하지 않는다. reply.statusCode는 아직 200일 수 있어 error로 판단한다
    Sentry.fastifyIntegration({ shouldHandleError: (error) => httpStatusOf(error) >= 500 }),
  ],
  // 위 설정으로도 남는 두 곳을 지운다
  beforeSend(event) {
    for (const exception of event.exception?.values ?? []) {
      // DrizzleQueryError의 메시지 끝에는 바인딩 값이 'params: …'로 붙는다
      exception.value = exception.value?.replace(/\nparams: [\s\S]*$/, '\nparams: [REDACTED]');
    }
    return event;
  },
  beforeSendSpan(span) {
    const path = span.attributes?.['url.path']; // Fastify span에는 쿼리스트링이 붙어 있다
    if (typeof path === 'string') span.attributes['url.path'] = path.split('?', 1)[0];
    return span;
  },
});
```

```typescript
// plugins/sentry.ts — 요청마다 분리된 scope에 붙인다
import * as Sentry from '@sentry/node';
import fp from 'fastify-plugin';

export default fp(async function sentryPlugin(fastify) {
  fastify.addHook('onRequest', async (request) => {
    Sentry.getIsolationScope().setTag('requestId', request.id); // 로그의 reqId와 같은 값
  });
});
```

사용자를 구분하려면 `authenticate`가 끝난 뒤 `Sentry.setUser({ id: request.user.sub })`로 ID만 넣는다. 위 OpenTelemetry SDK와 함께 쓰면 trace가 두 벌이 되므로 `tracesSampleRate`를 빼고 `Sentry.openTelemetryIntegration()`을 넣는다.

> **Fastify error handler와 사이드 이펙트의 분리 원칙**(`setErrorHandler`는 응답 생성, `onError`는 사이드 이펙트)은 [./error-handling.md](./error-handling.md#onerror-hook--sentry-통합)에 정식 정의가 있다.

## Health Check Routes

Kubernetes liveness/readiness probe용 health check route.

```typescript
// routes/health/index.ts
import type { FastifyInstance } from 'fastify';
import { sql } from 'drizzle-orm';

export default async function healthRoutes(fastify: FastifyInstance) {
  const config = { rateLimit: false }; // probe가 429를 받지 않게 한다

  // Liveness: 프로세스가 살아있는가? DB를 검사하면 DB 장애 때 모든 인스턴스가 재시작된다
  fastify.get('/health/live', { config }, async () => ({ status: 'ok' }));

  // Readiness: 트래픽을 받을 준비가 되었는가? (종료 중이거나 의존성이 죽었으면 503)
  fastify.get('/health/ready', { config }, async (request, reply) => {
    if (fastify.lifecycle.shuttingDown) {
      return reply.code(503).send({ status: 'shutting_down' });
    }

    const check = async (name: string, probe: () => Promise<unknown>) => {
      try {
        await probe();
        return [name, 'ok'] as const;
      } catch (err) {
        request.log.warn({ err, dependency: name }, 'Readiness check failed');
        return [name, 'fail'] as const;
      }
    };
    const results = await Promise.all([
      check('database', () => fastify.db.execute(sql`SELECT 1`)),
      ...(fastify.hasDecorator('redis') ? [check('redis', () => fastify.redis.ping())] : []),
    ]);
    const allOk = results.every(([, status]) => status === 'ok');

    return reply.code(allOk ? 200 : 503).send({
      status: allOk ? 'ready' : 'not_ready',
      checks: Object.fromEntries(results),
    });
  });
}
```

> **Liveness vs Readiness 구분 원칙**과 **Graceful Shutdown 패턴**은 [../observability.md](../observability.md#6-health-checks)와 [../resilience.md](../resilience.md#graceful-shutdown)에 정식 정의가 있다.
> **Fastify graceful shutdown 구현**(`lifecycle.shuttingDown`, `fastify.close()`, `onClose` hook, signal handler)은 [./resilience.md](./resilience.md)에 정식 정의가 있다.

## Related

- [../observability.md](../observability.md) — Observability 3 pillars, Pino 레벨 가이드, RED 메트릭, OpenTelemetry 이론
- [./error-handling.md](./error-handling.md) — `setErrorHandler`, `onError`, `onResponse` hook
- [./resilience.md](./resilience.md) — Fastify graceful shutdown
- [./architecture.md](./architecture.md) — Plugin 등록 순서 (Infrastructure layer)
- [../debugging.md](../debugging.md) — 로그 기반 디버깅·trace 연계
