# Fastify Resilience

> 이 파일은 **Fastify 5** (5.12.10 이상) 전용 구현을 다룬다.
> Framework-agnostic 복원력 패턴 이론(Circuit Breaker, Retry, Bulkhead, Timeout, Chaos Engineering)은 [../resilience.md](../resilience.md)를 참조하라.

## 목차

1. [Graceful Shutdown with Fastify](#graceful-shutdown-with-fastify)
2. [Signal Handler 통합](#signal-handler-통합)
3. [onClose Hook](#onclose-hook)
4. [Circuit Breaker를 decorator로 등록](#circuit-breaker를-decorator로-등록)
5. [Related](#related)

## Graceful Shutdown with Fastify

`fastify.close()`는 Fastify의 **공식 graceful shutdown 메소드**로, 다음을 수행한다:

1. **새 요청 거부** — HTTP server가 새 connection을 accept하지 않음
2. **진행 중 요청 완료 대기** — 기존 요청은 정상 처리됨
3. **`onClose` hook 실행** — 등록된 모든 `onClose` hook이 역순으로 실행
4. **리소스 정리** — DB connection, Redis, 외부 SDK 등

`close()`가 하지 않는 것은 직접 넣는다: readiness를 503으로 바꾸고 기다리기, 강제 종료 상한, 응답을 마친 keep-alive 연결 끊기. 마지막을 빠뜨리면 종료 직전에 응답을 받은 연결이 `keepAliveTimeout`(기본 72초)까지 남아 `close()`가 끝나지 않는다.

```typescript
// plugins/lifecycle.ts
import fp from 'fastify-plugin';

export default fp(async function lifecyclePlugin(fastify) {
  fastify.decorate('lifecycle', { shuttingDown: false }); // /health/ready가 보고 503을 돌려준다

  fastify.addHook('onSend', async (_request, reply) => {
    if (fastify.lifecycle.shuttingDown) reply.header('connection', 'close');
  });
}, { name: 'lifecycle-plugin' });

declare module 'fastify' {
  interface FastifyInstance {
    lifecycle: { shuttingDown: boolean };
  }
}
```

> **Graceful Shutdown 패턴 이론**(단계, 순서, deadline)은 [../resilience.md](../resilience.md#graceful-shutdown)에 정식 정의가 있다.
> 이 파일은 Fastify `close()`와 `onClose` hook 통합 패턴에 집중한다.

## Signal Handler 통합

SIGINT/SIGTERM을 받으면 readiness를 내리고, 트래픽이 빠지기를 기다린 뒤 `fastify.close()`를 호출한다.

```typescript
// server.ts — 환경 변수는 여기서만 읽는다
import { setTimeout as sleep } from 'node:timers/promises';
import { buildApp } from './app.js';
import { loggerOptions } from './config/logger.js';
import { env } from './env.js'; // 시작할 때 zod로 검증한 값 (../security.md 6절)

const isProduction = env.NODE_ENV === 'production';
const DRAIN_MS = isProduction ? 10_000 : 0; // LB가 이 인스턴스를 목록에서 뺄 시간
const FORCE_EXIT_MS = 25_000; // 플랫폼 유예(Kubernetes 기본 30초)보다 짧게

const app = await buildApp({
  databaseUrl: env.DATABASE_URL,
  redisUrl: env.REDIS_URL,
  accessSecret: env.JWT_ACCESS_SECRET,
  refreshSecret: env.JWT_REFRESH_SECRET,
  allowedOrigins: ['https://app.example.com'],
  trustProxy: ['10.0.0.0/8'],
  logger: loggerOptions({ level: 'info', pretty: !isProduction }),
});

async function shutdown(signal: string) {
  if (app.lifecycle.shuttingDown) return; // 신호가 두 번 와도 한 번만
  app.lifecycle.shuttingDown = true;
  app.log.info({ signal }, 'Received shutdown signal');

  setTimeout(() => {
    app.log.fatal('Shutdown deadline exceeded, forcing exit');
    process.exit(1);
  }, FORCE_EXIT_MS).unref();

  try {
    await sleep(DRAIN_MS); // 이 동안 들어온 요청은 계속 처리한다
    await app.close(); // 새 연결 거부, 진행 중 요청 완료 대기 → onClose hook
    app.log.info('Server shut down gracefully');
    process.exit(0);
  } catch (err) {
    app.log.error({ err }, 'Error during shutdown');
    process.exit(1);
  }
}

process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

await app.listen({ port: env.PORT, host: '0.0.0.0' });
```

### Shutdown 시 health check를 unhealthy로

`close()`를 부르기 **전에** `/health/ready`가 503을 돌려줘야 한다. 바로 닫으면 LB가 아직 목록에서 빼지 않은 동안 온 요청이 연결 오류가 된다. `lifecycle.shuttingDown`을 읽는 health route는 [./observability.md](./observability.md#health-check-routes)에 정식 정의가 있다.

## onClose Hook

`onClose` hook은 `fastify.close()` 호출 시 **plugin별로 리소스를 정리**할 수 있는 공식 hook이다. DB plugin, Redis plugin 등에서 사용한다.

```typescript
// plugins/db.ts
import fp from 'fastify-plugin';
import { Pool } from 'pg';
import { drizzle } from 'drizzle-orm/node-postgres';
import * as schema from '../db/schema/index.js';
import type { DrizzleDB } from '../db/types.js'; // NodePgDatabase<typeof schema>

export default fp<{ databaseUrl: string }>(async function dbPlugin(fastify, { databaseUrl }) {
  const pool = new Pool({
    connectionString: databaseUrl,
    max: 10, // 인스턴스 수 × max < max_connections - 관리용 여유
    connectionTimeoutMillis: 5_000,
  });

  // 유휴 연결이 끊기면 'error'가 발생한다. 리스너가 없으면 프로세스가 죽는다
  pool.on('error', (err) => fastify.log.error({ err }, 'Idle database client error'));

  const db: DrizzleDB = drizzle(pool, { schema });
  fastify.decorate('db', db);

  // Fastify 종료 시 pool 정리
  fastify.addHook('onClose', async () => {
    await pool.end();
    fastify.log.info('Database pool closed');
  });
}, { name: 'db-plugin' });

declare module 'fastify' {
  interface FastifyInstance {
    db: DrizzleDB;
  }
}
```

```typescript
// plugins/redis.ts
import fp from 'fastify-plugin';
import { Redis } from 'ioredis';

export default fp<{ redisUrl: string }>(async function redisPlugin(fastify, { redisUrl }) {
  // Redis가 죽으면 바로 실패시킨다. 기본값은 명령을 쌓아 두고 재시도해 rate limit을 거치는
  // 모든 요청이 함께 멈춘다 (BullMQ 연결은 설정이 달라 따로 만든다)
  const redis = new Redis(redisUrl, {
    enableOfflineQueue: false,
    maxRetriesPerRequest: 1,
    commandTimeout: 1_000,
  });
  redis.on('error', (err) => fastify.log.error({ err }, 'Redis client error'));

  fastify.decorate('redis', redis);

  fastify.addHook('onClose', async () => {
    // enableOfflineQueue가 false면 끊긴 상태의 quit()은 오류를 던져 app.close()까지 실패시킨다
    if (redis.status === 'ready') await redis.quit();
    else redis.disconnect();
    fastify.log.info('Redis connection closed');
  });
}, { name: 'redis-plugin' });

declare module 'fastify' {
  interface FastifyInstance {
    redis: Redis;
  }
}
```

**장점**: Plugin이 자신의 리소스 정리 책임을 지므로, `server.ts`에서 별도로 `pool.end()`, `redis.quit()`를 호출할 필요가 없다. BullMQ worker를 같은 프로세스에서 돌리면 DB·Redis plugin보다 **나중에** 등록한 plugin의 `onClose`에서 `worker.close()`를 부른다. 역순으로 실행되므로 worker가 먼저 닫힌다.

## Circuit Breaker를 decorator로 등록

Framework-agnostic `CircuitBreaker` 클래스를 Fastify plugin으로 감싸 route handler에서 재사용할 수 있게 한다.

```typescript
// plugins/circuit-breaker.ts
import fp from 'fastify-plugin';
import { CircuitBreaker, isUpstreamFailure } from '../lib/circuit-breaker.js';

export default fp(async function circuitBreakerPlugin(fastify) {
  // 서비스별 circuit breaker 인스턴스 생성
  fastify.decorate('paymentCircuit', new CircuitBreaker({
    failureThreshold: 5,
    resetTimeoutMs: 30000,
    halfOpenMaxAttempts: 3,
    isFailure: isUpstreamFailure, // 카드 거절 같은 4xx는 세지 않는다
  }));
}, { name: 'circuit-breaker-plugin' });

// TypeScript 타입 확장
declare module 'fastify' {
  interface FastifyInstance {
    paymentCircuit: CircuitBreaker;
  }
}
```

Handler에서 사용:

```typescript
export async function createPayment(
  request: FastifyRequest<{ Body: { orderId: number } }>,
  reply: FastifyReply,
) {
  const { orderService, paymentCircuit, stripe } = request.server;

  // body에서는 주문 ID만 받는다. 금액을 body에서 받으면 클라이언트가 가격을 정하게 된다
  const order = await orderService.findOwned(request.body.orderId, Number(request.user.sub));
  if (order.status !== 'submitted') throw new ConflictError('Order is not payable.');

  const intent = await paymentCircuit.execute(() =>
    stripe.paymentIntents.create(
      { amount: order.totalAmount, currency: 'krw', metadata: { orderId: String(order.id) } },
      { idempotencyKey: `order-${order.id}-payment` }, // 더블 클릭·재시도에도 결제는 하나
    ),
  );

  return reply.code(201).send({ data: { clientSecret: intent.client_secret } });
}
```

> **CircuitBreaker 클래스 구현**(CLOSED/OPEN/HALF_OPEN 전이, `isFailure`)과 **CircuitOpenError fallback 패턴**은 [../resilience.md](../resilience.md#circuit-breaker-pattern)에 정식 정의가 있다.

### Rate Limit Context (FastifyRequest 사용)

요청마다 계산하는 값은 getter decorator로 노출한다. `onRequest` hook에서 미리 계산하면 인증(`preHandler`) 전이라 `request.user`가 비어 있어 항상 IP가 된다.

```typescript
export default fp(async function rateLimitContextPlugin(fastify) {
  fastify.decorateRequest('rateLimitKey', {
    getter(this: FastifyRequest) {
      return this.user ? `user:${this.user.sub}` : `ip:${normalizeIP(this.ip)}`;
    },
  });
});

declare module 'fastify' {
  interface FastifyRequest {
    rateLimitKey: string;
  }
}
```

## Related

- [../resilience.md](../resilience.md) — Circuit Breaker, Retry, Bulkhead, Timeout 이론과 framework-agnostic 구현
- [./observability.md](./observability.md) — Health check routes (shutdown 시 unhealthy 처리)
- [./error-handling.md](./error-handling.md) — `CircuitOpenError`(503) 응답 처리
- [./architecture.md](./architecture.md) — Plugin 등록 순서 (`onClose` hook은 역순 실행)
- [../deployment.md](../deployment.md) — Kubernetes preStop, graceful termination
