# NestJS Lifecycle Hooks & Graceful Shutdown

> 이 파일은 **NestJS 12** 기준이다. 11(11.2.13 이상)에서 다른 점은 해당 위치에 표시한다.
> Framework-agnostic graceful shutdown 절차(SIGTERM 처리, in-flight request 완료, connection drain)는 [../resilience.md#graceful-shutdown](../resilience.md#graceful-shutdown)에 정식 정의가 있다.

## 목차

1. [전체 Lifecycle Phase](#전체-lifecycle-phase)
2. [Hook 목록 및 호출 순서](#hook-목록-및-호출-순서)
3. [`onModuleInit` / `onApplicationBootstrap` — 초기화](#onmoduleinit--onapplicationbootstrap--초기화)
4. [`enableShutdownHooks()` — 필수 opt-in](#enableshutdownhooks--필수-opt-in)
5. [`onModuleDestroy` / `beforeApplicationShutdown` / `onApplicationShutdown`](#종료-hook)
6. [Kubernetes SIGTERM 통합](#kubernetes-sigterm-통합)
7. [실무 Graceful Shutdown 패턴](#실무-graceful-shutdown-패턴)
8. [안티패턴](#안티패턴)
9. [Related](#related)
10. [References](#references-공식-문서)

> **Graceful shutdown의 이론적 원칙**(SIGTERM 처리, load balancer draining, in-flight 완료, 재시작 시 coordination)은 [../resilience.md#graceful-shutdown](../resilience.md#graceful-shutdown)에 정식 정의가 있다.
> 이 파일은 NestJS lifecycle hook API와 Kubernetes 연동에 집중한다.

## 전체 Lifecycle Phase

공식 문서가 정의하는 세 단계:

```
┌──────────────────────────────────────────────────┐
│                                                  │
│  [1] INITIALIZING                                │
│      ├─ onModuleInit                             │
│      └─ onApplicationBootstrap                   │
│                                                  │
│  [2] RUNNING                                     │
│      └─ (app.listen → 요청 처리)                 │
│                                                  │
│  [3] TERMINATING (SIGTERM 또는 app.close)         │
│      ├─ onModuleDestroy                          │
│      ├─ beforeApplicationShutdown                │
│      │   (→ HTTP 서버·microservice 닫기)          │
│      └─ onApplicationShutdown                    │
│                                                  │
└──────────────────────────────────────────────────┘
```

## Hook 목록 및 호출 순서

| Hook | 호출 시점 |
|---|---|
| `onModuleInit()` | host module의 의존성이 resolve 된 직후 |
| `onApplicationBootstrap()` | **모든 모듈이 초기화된 후**, `listen` 호출 전 |
| `onModuleDestroy()` | 종료 신호 수신 후 (SIGTERM 등). **HTTP 서버는 아직 요청을 받는다** |
| `beforeApplicationShutdown()` | 모든 `onModuleDestroy`가 완료된 후. HTTP 서버는 아직 열려 있고, 이 hook이 끝나면 닫기 시작한다 |
| `onApplicationShutdown()` | HTTP 서버가 닫힌 후 (처리 중이던 요청까지 끝난 뒤) |

각 hook은 interface로 제공되며, 구현 클래스는 해당 interface를 `implements`한다.

```typescript
import {
  Injectable,
  OnModuleInit,
  OnModuleDestroy,
  OnApplicationBootstrap,
  OnApplicationShutdown,
  BeforeApplicationShutdown,
} from '@nestjs/common';
```

> **중요 경고**:
> 1. (공식 인용) *"The lifecycle hooks listed above are not triggered for request-scoped classes. Request-scoped classes are not tied to the application lifecycle."*
> 2. 초기화 hook은 모듈 단위로, 앞 모듈을 `await`한 뒤 실행된다. **깊게 import된 모듈과 `@Global()` 모듈이 먼저, 루트 모듈이 마지막**이다. **종료 hook은 반대 순서**다. 그래서 `@Global()` `DatabaseModule`의 연결은 feature 모듈의 worker가 닫힌 뒤에 닫힌다. 11에서는 같은 모듈 안의 hook이 동시에 실행되므로, 순서가 필요한 둘은 다른 모듈에 둔다.
> 3. (공식 인용) *"`onModuleInit` and `onApplicationBootstrap` are only triggered if you explicitly call `app.init()` or `app.listen()`."*

## `onModuleInit` / `onApplicationBootstrap` — 초기화

두 hook의 차이:

- `onModuleInit` — import한 모듈의 `onModuleInit`이 먼저 끝난 뒤 호출. 그 provider는 안전하게 쓸 수 있다. 순환 의존(`forwardRef`)이거나 `ModuleRef`로 import 관계 밖의 provider를 가져오면 아직 준비가 안 됐을 수 있다.
- `onApplicationBootstrap` — **모든 모듈**의 `onModuleInit`이 끝나야 호출. 어느 모듈의 provider든 확실히 사용할 수 있다.

### 예시: Database connection 검증

```typescript
// src/core/database/database-check.service.ts
import { Inject, Injectable, Logger, OnApplicationBootstrap } from '@nestjs/common';
import { sql } from 'drizzle-orm';
import { DATABASE_CONNECTION } from './database.tokens';
import type { Database } from './database.types';

@Injectable()
export class DatabaseHealthCheckService implements OnApplicationBootstrap {
  private readonly logger = new Logger(DatabaseHealthCheckService.name);

  constructor(@Inject(DATABASE_CONNECTION) private readonly db: Database) {}

  async onApplicationBootstrap(): Promise<void> {
    try {
      await this.db.execute(sql`SELECT 1`);
      this.logger.log('Database connection verified');
    } catch (error) {
      this.logger.error({ err: error }, 'Database health check failed');
      throw error; // app 부트스트랩 실패 — fail-fast
    }
  }
}
```

공식 인용: *"Both the `OnModuleInit` and `OnApplicationBootstrap` hooks allow you to defer the application initialization process (return a `Promise` or mark the method as `async`)."*

### 예시: Cache warm-up

```typescript
@Injectable()
export class ConfigCacheService implements OnApplicationBootstrap {
  private cache: Record<string, unknown> = {};

  constructor(@Inject(DATABASE_CONNECTION) private readonly db: Database) {}

  async onApplicationBootstrap(): Promise<void> {
    // 모든 모듈 초기화 후 DB 조회 안전
    const rows = await this.db.query.config.findMany();
    this.cache = Object.fromEntries(rows.map((r) => [r.key, r.value]));
  }
}
```

## `enableShutdownHooks()` — 필수 opt-in

공식 인용: *"Shutdown hook listeners consume system resources, so they are disabled by default. To use shutdown hooks, you **must enable listeners** by calling `enableShutdownHooks()`."*

```typescript
// main.ts
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';

async function bootstrap(): Promise<void> {
  const app = await NestFactory.create(AppModule, { bufferLogs: true });
  // app.useLogger(...) — ./observability.md

  // ← 반드시 호출. 이거 없으면 종료 hook 없이 SIGTERM에 즉시 죽는다
  app.enableShutdownHooks(undefined, { useProcessExit: true });

  // 강제 종료 상한. 플랫폼이 SIGKILL을 보내기(기본 30초) 전에 스스로 끝낸다
  process.once('SIGTERM', () => {
    setTimeout(() => process.exit(1), 25_000).unref(); // unref: 정상 종료를 붙잡지 않는다
  });

  await app.listen(process.env.PORT ?? 3000);
}
bootstrap();
```

- **`useProcessExit: true`** (11.1.10부터): 기본 동작은 hook이 끝난 뒤 같은 신호를 자신에게 다시 보내 죽는 것이라 `exit` 이벤트가 나지 않는다. 그러면 Pino가 버퍼를 비우지 못해 `onApplicationShutdown`에서 남긴 로그가 사라진다. 이 옵션을 켜면 정상 종료 코드가 143이 아니라 0이 된다.
- **상한 타이머**: Nest에는 종료 전체의 시간 제한이 없다. 끝나지 않는 job이나 SSE 응답 하나가 종료를 막으면 SIGKILL까지 매달린다. 플랫폼 유예 시간을 늘리면 25초도 함께 늘린다.

> **공식 경고 (Windows)**: *"SIGTERM will never work on Windows because killing a process in the task manager is unconditional."* Windows에서는 `SIGINT`, `SIGBREAK`만 동작한다. production은 Linux를 기준으로 설계하라.
>
> **공식 경고 (Multi-app)**: `enableShutdownHooks`는 신호 listener를 등록한다. 한 프로세스에서 Nest 앱을 여러 개 띄우면(병렬 테스트 등) Node가 listener가 너무 많다고 경고할 수 있다.

## 종료 Hook

SIGTERM 수신 시 순서:

```
signal (SIGTERM) 수신
      ↓
1. onModuleDestroy()
      ↓ (모든 module 완료 대기)
2. beforeApplicationShutdown()
      ↓  Terminus: ready → 503, 트래픽이 빠질 때까지 대기
   HTTP 서버 닫기 (새 연결 거부, 처리 중인 요청은 끝까지)
      ↓
3. onApplicationShutdown()
      ↓  feature 모듈: worker.close() → 전역 모듈: DB·Redis 닫기
   process exit
```

`beforeApplicationShutdown`과 `onApplicationShutdown`은 signal 이름(`'SIGTERM'`, `'SIGINT'`)을 첫 번째 파라미터로 받는다. `onModuleDestroy`는 인자를 받지 않는다.

### `onModuleDestroy`

HTTP 요청 처리와 무관한 것(주기 작업 timer, outbox relay loop 등)을 멈출 때 쓴다. **요청이나 job이 쓰는 DB·Redis 연결은 여기서 닫지 않는다.** HTTP 서버가 아직 요청을 받고 있어, 닫는 순간부터 그 연결을 쓰는 요청이 모두 실패한다.

```typescript
@Injectable()
export class CacheRefreshService implements OnModuleInit, OnModuleDestroy {
  private timer?: NodeJS.Timeout;

  onModuleInit(): void {
    this.timer = setInterval(() => void this.refresh(), 60_000);
  }

  onModuleDestroy(): void {
    clearInterval(this.timer);
  }

  private async refresh(): Promise<void> {
    // ... 예외는 여기서 잡아 로그로 남긴다 (밖에서 기다리는 코드가 없다)
  }
}
```

### `beforeApplicationShutdown`

`onModuleDestroy` 이후, HTTP 서버를 닫기 이전. 서버가 아직 정상 응답하므로 **트래픽이 빠지기를 기다리는 자리**다. `@nestjs/terminus`가 이 hook에서 ready를 503으로 바꾸고 기다린다([아래](#1-ready를-503으로-바꾸고-기다리기)).

### `onApplicationShutdown`

HTTP server가 완전히 닫힌 후. worker와 공유 연결(DB, Redis)을 닫는다.

```typescript
// src/core/redis/redis-lifecycle.service.ts — @Global() RedisModule의 providers에 등록
import { Inject, Injectable, Logger, OnApplicationShutdown } from '@nestjs/common';
import type { Redis } from 'ioredis';
import { REDIS_CLIENT } from './redis.tokens';

@Injectable()
export class RedisLifecycleService implements OnApplicationShutdown {
  private readonly logger = new Logger(RedisLifecycleService.name);

  constructor(@Inject(REDIS_CLIENT) private readonly redis: Redis) {}

  async onApplicationShutdown(): Promise<void> {
    // enableOfflineQueue가 false면 끊긴 상태의 quit()은 오류를 던져 종료를 실패시킨다
    if (this.redis.status === 'ready') await this.redis.quit();
    else this.redis.disconnect();
    this.logger.log('Redis connection closed');
  }
}
```

DB pool은 [./drizzle-integration.md](./drizzle-integration.md#pool-종료-service)의 `PoolLifecycleService`가 같은 방식으로 닫는다.

## Kubernetes SIGTERM 통합

Kubernetes가 Pod을 종료할 때의 전체 흐름:

```
1. kubectl delete pod
      ↓
2. terminationGracePeriodSeconds 타이머 시작 (기본 30초)
   + Pod을 endpoints에서 제거 시작 (asynchronous)
      ↓
3. preStop hook 실행 (있으면) — 이 시간도 타이머에 포함된다
      ↓
4. container에 SIGTERM 전송
      ↓
5. NestJS가 hook 실행
      ↓
6. timer 만료 시 SIGKILL (강제 종료)
```

**문제**: endpoints 제거와 SIGTERM이 함께 진행되므로, SIGTERM을 받은 직후 몇 초간은 **여전히 트래픽이 들어올 수 있다**. 이 race window 동안 서버를 열어 두어야 한다. 앱이 `gracefulShutdownTimeoutMs`로 스스로 기다리면 `preStop` sleep은 필요 없다. 앱이 기다리지 못할 때만 `preStop`을 쓰고, 그 시간만큼 `terminationGracePeriodSeconds`를 늘린다.

### Deployment YAML 예시

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: nestjs-app
spec:
  template:
    spec:
      terminationGracePeriodSeconds: 30  # 앱의 강제 종료 상한(25초)보다 길어야 한다
      containers:
        - name: app
          image: my-nestjs-app:latest
          ports:
            - containerPort: 3000
          readinessProbe:
            httpGet:
              path: /health/ready
              port: 3000
            periodSeconds: 5
            timeoutSeconds: 2
            failureThreshold: 3
          livenessProbe:
            httpGet:
              path: /health/live
              port: 3000
            periodSeconds: 10
            failureThreshold: 3
```

### Readiness vs Liveness probe

- **Readiness probe** (`/health/ready`): 트래픽을 받을 준비가 되었는가? (DB·Redis 연결 OK? 종료 중이 아닌가?)
- **Liveness probe** (`/health/live`): 프로세스가 응답하는가? 외부 의존성은 보지 않는다

NestJS 측 구현은 [./observability.md](./observability.md#nestjsterminus-health-check)에서 `@nestjs/terminus`로 다룬다.

## 실무 Graceful Shutdown 패턴

### 1. ready를 503으로 바꾸고 기다리기

flag만 바꾸고 바로 서버를 닫으면 load balancer가 503을 볼 시간이 없다. Terminus가 두 가지를 함께 하므로 상태 flag를 따로 만들지 않는다.

```typescript
// src/core/health/health.module.ts
TerminusModule.forRoot({ gracefulShutdownTimeoutMs: 5_000 })
```

`beforeApplicationShutdown`에서 `health.check()`를 쓰는 endpoint(`/health/ready`)가 503 `shutting_down`이 되고, 5초 동안 일반 요청은 계속 처리한 뒤 HTTP 서버를 닫는다. 대기는 **SIGTERM일 때만** 한다(`app.close()`나 SIGINT에는 바로 닫는다).

- 대기 시간은 endpoints 제거가 전파되는 시간보다 길게, 강제 종료 상한(25초)에서 요청·job 처리 시간을 뺀 값보다 짧게 잡는다.
- Nest 12의 `return503OnClosing` 옵션과 함께 쓰지 않는다. 종료가 시작되자마자 모든 요청을 503으로 거절하므로 기다리는 의미가 없어진다.

### 2. BullMQ worker 정리

```typescript
import { Inject, Injectable, Logger, OnApplicationShutdown, OnModuleInit } from '@nestjs/common';
import { Worker, type ConnectionOptions, type Job } from 'bullmq';
import { QUEUE_CONNECTION } from '../../core/queue/queue.tokens';

@Injectable()
export class OrderProcessorWorker implements OnModuleInit, OnApplicationShutdown {
  private readonly logger = new Logger(OrderProcessorWorker.name);
  private worker!: Worker;

  constructor(@Inject(QUEUE_CONNECTION) private readonly connection: ConnectionOptions) {}

  onModuleInit(): void {
    this.worker = new Worker('orders', (job) => this.processOrder(job), {
      connection: this.connection,
    });
    this.worker.on('error', (err) => this.logger.error({ err }, 'Worker error'));
  }

  async onApplicationShutdown(): Promise<void> {
    // 새 job 수신 차단 + 현재 job 완료 대기 (공식 BullMQ API)
    await this.worker.close();
  }

  private async processOrder(job: Job): Promise<void> {
    // ...
  }
}
```

- **feature 모듈에 둔다.** 종료 hook은 전역 모듈이 마지막이라, job이 끝날 때까지 DB·Redis가 열려 있다.
- **`queue.pause()`로 worker를 멈추지 않는다.** 큐 전체를 멈추는 명령이라 Redis에 남아, 다른 인스턴스와 다음 배포의 worker까지 job을 받지 못한다.
- `@nestjs/bullmq`의 `@Processor`를 쓰면 worker를 `onModuleDestroy`에서 자동으로 닫는다. DB·Redis는 그보다 뒤에 닫히므로 추가 코드가 필요 없다.
- 상한(25초)보다 오래 걸리는 job은 중간에 끊겨 stalled로 다시 실행된다. job을 멱등하게 만들거나 유예 시간과 상한을 함께 늘린다.

### 3. HTTP keep-alive 연결 drain

Node.js의 `server.close()`는 새 연결을 거부하고 유휴 keep-alive 연결을 닫은 뒤, 처리 중인 요청이 끝나기를 기다린다. Nest가 종료 때 이것을 호출하므로 보통은 할 일이 없다.

`server.closeAllConnections()`와 `forceCloseConnections: true`는 **처리 중인 요청까지 끊는다**. SSE처럼 스스로 끝나지 않는 응답이 종료를 막을 때만 쓴다. 유휴 연결만 닫으려면 `server.closeIdleConnections()`를 쓴다.

자세한 내용은 [../resilience.md#graceful-shutdown](../resilience.md#graceful-shutdown) 참조.

## 안티패턴

### 1. `enableShutdownHooks()` 누락

```typescript
// ❌ hook이 절대 실행되지 않는다 — 처리 중인 요청과 job이 그대로 끊긴다
const app = await NestFactory.create(AppModule);
await app.listen(3000);
```

`app.enableShutdownHooks()`를 반드시 호출하라.

### 2. `onModuleInit`에서 순환 의존 모듈의 provider 사용

```typescript
// ❌ UsersModule과 OrdersModule이 서로 import — UsersService의 onModuleInit이 끝났다는 보장이 없다
@Injectable()
export class OrdersService implements OnModuleInit {
  constructor(
    @Inject(forwardRef(() => UsersService)) private readonly usersService: UsersService,
  ) {}

  async onModuleInit() {
    const users = await this.usersService.findAll(); // 위험
  }
}
```

한 방향으로 import한 모듈이면 `onModuleInit`에서 써도 된다. 순환 의존은 먼저 없애고, 없앨 수 없으면 `onApplicationBootstrap`을 써라.

### 3. Request-scoped provider에 lifecycle hook

```typescript
// ❌ 공식 경고: 이 hook들은 호출되지 않는다
@Injectable({ scope: Scope.REQUEST })
export class MyService implements OnModuleInit {
  onModuleInit() { /* 절대 실행 안 됨 */ }
}
```

### 4. 공유 연결을 일찍 닫기

```typescript
// ❌ HTTP 서버가 아직 요청을 받는 중인데 pool을 닫는다
async onModuleDestroy() {
  await this.pool.end(); // 이후 들어온 요청과 실행 중인 job이 모두 실패
}
```

DB·Redis는 전역 모듈의 `onApplicationShutdown`에서 닫는다. 종료 시점에 DB에 남길 기록(audit log 등)은 feature 모듈의 `onApplicationShutdown`이나 그 이전 hook에서 쓴다. 그때까지는 연결이 열려 있다.

### 5. `terminationGracePeriodSeconds`가 너무 짧음

```yaml
# ❌ 앱의 강제 종료 상한(25초)보다 짧다
terminationGracePeriodSeconds: 10
```

`preStop + 강제 종료 상한 < terminationGracePeriodSeconds`를 지킨다. 긴 job이 있으면 60~120초로 늘리고 상한도 함께 늘린다.

### 6. SIGTERM에서 `process.exit()` 즉시 호출

```typescript
// ❌ lifecycle hook이 끝나기 전에 종료
process.on('SIGTERM', () => process.exit(0));
```

이 코드가 있으면 Nest의 `enableShutdownHooks`가 무효가 된다. 위의 상한 타이머처럼 **시간이 다 됐을 때만** 부른다.

## Related

- [../resilience.md](../resilience.md#graceful-shutdown) — Graceful shutdown 이론, in-flight 관리, deployment coordination
- [./observability.md](./observability.md#nestjsterminus-health-check) — `@nestjs/terminus` 기반 health check
- [./drizzle-integration.md](./drizzle-integration.md) — DB connection close on shutdown
- [./microservices.md](./microservices.md) — Hybrid app 종료
- [../deployment.md](../deployment.md) — Kubernetes, Railway 배포
- [../fastify/resilience.md](../fastify/resilience.md) — Fastify `onClose` hook 비교

## References (공식 문서)

- [NestJS Docs — Lifecycle Events](https://docs.nestjs.com/fundamentals/lifecycle-events) — `OnModuleInit`, `OnApplicationBootstrap`, `OnModuleDestroy`, `BeforeApplicationShutdown`, `OnApplicationShutdown` interface와 실행 순서, `enableShutdownHooks()` opt-in, Windows 플랫폼 제약, multi-app listener 경고, request-scoped 제외 경고
- [NestJS Docs — Keep alive connections](https://docs.nestjs.com/faq/keep-alive-connections) — 종료 시 연결 처리, `forceCloseConnections`, `return503OnClosing`
- [Node.js Process Signal Events](https://nodejs.org/api/process.html#process_signal_events) — SIGTERM, SIGINT, SIGBREAK 동작
- [Kubernetes — Termination of Pods](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/#pod-termination) — `terminationGracePeriodSeconds`, `preStop` hook
