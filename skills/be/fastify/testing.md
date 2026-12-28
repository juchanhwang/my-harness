# Fastify Testing

> 이 파일은 **Fastify 5** (5.12.10 이상) 전용 구현을 다룬다.
> Framework-agnostic 테스트 전략(테스트 피라미드, Unit vs Integration vs E2E, Test Doubles)은 [../testing.md](../testing.md)를 참조하라.

## 목차

1. [Integration Testing with `app.inject()`](#integration-testing-with-appinject)
2. [buildApp 패턴](#buildapp-패턴)
3. [인증 토큰 발급 테스트](#인증-토큰-발급-테스트)
4. [테스트 Setup/Teardown](#테스트-setupteardown)
5. [Related](#related)

## Integration Testing with `app.inject()`

Fastify의 `inject()`는 실제 TCP listen 없이 전체 스택(hooks, plugins, routes, serializer)을 실행하는 메소드다. **네트워크 overhead 없이** HTTP 요청을 시뮬레이션한다.

### 장점

* **빠르다** — 실제 소켓 open/close 없음
* **deterministic** — 포트 충돌 없음
* **전체 스택 검증** — validation, auth, error handler 모두 실행
* **Vitest 호환** — 비동기 API 그대로 사용 가능

### 기본 사용법

```typescript
// src/routes/users/users.integration.test.ts
import { describe, it, expect, beforeAll, afterAll, beforeEach } from 'vitest';
import type { FastifyInstance } from 'fastify';
import { buildTestApp, resetDb } from '../../../test/app.js';

const password = 'correct-horse-battery';

describe('Users API', () => {
  let app: FastifyInstance;

  beforeAll(async () => {
    app = await buildTestApp();
    await app.ready();
  });

  afterAll(async () => {
    await app.close();
  });

  beforeEach(async () => {
    await resetDb(app);
  });

  describe('POST /api/v1/users', () => {
    it('should create a user', async () => {
      const response = await app.inject({
        method: 'POST',
        url: '/api/v1/users',
        payload: { email: 'test@example.com', name: 'Test User', password },
      });

      expect(response.statusCode).toBe(201);
      const body = response.json();
      expect(body.data.email).toBe('test@example.com');
      expect(body.data).not.toHaveProperty('passwordHash');
    });

    it('should return 409 for duplicate email', async () => {
      const payload = { email: 'dup@example.com', name: 'User', password };

      await app.inject({ method: 'POST', url: '/api/v1/users', payload });
      const response = await app.inject({ method: 'POST', url: '/api/v1/users', payload });

      expect(response.statusCode).toBe(409);
      const body = response.json();
      expect(body.type).toContain('conflict');
    });

    it('should return 400 for invalid email', async () => {
      const response = await app.inject({
        method: 'POST',
        url: '/api/v1/users',
        payload: { email: 'not-an-email', name: 'User', password },
      });

      expect(response.statusCode).toBe(400);
    });
  });
});
```

## buildApp 패턴

테스트와 실제 서버가 같은 Fastify 인스턴스 설정을 공유하도록 **factory 함수**로 분리한다. DB 주소와 비밀값은 `buildApp`의 인자로 넘긴다. plugin이 `DATABASE_URL`을 직접 읽으면 `beforeEach`의 삭제가 개발 DB에서 실행될 수 있다.

> `buildApp`과 `BuildAppOptions` 전체는 [./architecture.md](./architecture.md#plugin-등록-순서)에, `buildApp`을 부르는 `server.ts`는 [./resilience.md](./resilience.md#signal-handler-통합)에 정식 정의가 있다.

```typescript
// test/app.ts — 모든 통합 테스트가 이 함수로만 앱을 만든다
import type { FastifyInstance } from 'fastify';
import { sql } from 'drizzle-orm';
import { buildApp, type BuildAppOptions } from '../src/app.js';
import { testDatabaseUrl } from './test-db.js';

export function buildTestApp(overrides: Partial<BuildAppOptions> = {}): Promise<FastifyInstance> {
  return buildApp({
    databaseUrl: testDatabaseUrl(),
    accessSecret: 'test-access-secret-at-least-32-chars',
    refreshSecret: 'test-refresh-secret-at-least-32-chars',
    allowedOrigins: ['https://app.example.com'],
    logger: false,
    ...overrides,
  });
}

export async function resetDb(app: FastifyInstance) {
  // CASCADE가 FK로 이어진 테이블(orders, auth_sessions 등)까지 비운다
  await app.db.execute(sql`TRUNCATE users, products, outbox_events RESTART IDENTITY CASCADE`);
}
```

## 인증 토큰 발급 테스트

`@fastify/jwt`의 `access` namespace로 테스트 중 토큰을 직접 발급한다. `authenticate`를 가짜로 바꾸지 않는다. 바꾸면 인증 결함이 테스트에 드러나지 않는다.

```typescript
describe('GET /api/v1/users/:id (authenticated)', () => {
  const createUser = async (email: string): Promise<number> => {
    const res = await app.inject({
      method: 'POST',
      url: '/api/v1/users',
      payload: { email, name: 'Auth User', password },
    });
    return res.json().data.id;
  };
  const bearer = (userId: number) => ({
    authorization: `Bearer ${app.jwt.access.sign({ sub: String(userId), role: 'user' })}`,
  });

  it('should return user with valid token', async () => {
    const userId = await createUser('auth@example.com');
    const response = await app.inject({ url: `/api/v1/users/${userId}`, headers: bearer(userId) });

    expect(response.statusCode).toBe(200);
  });

  it('should return 401 without token', async () => {
    const response = await app.inject({ url: '/api/v1/users/1' });

    expect(response.statusCode).toBe(401);
  });

  it("should return 404 for another user's id", async () => {
    const me = await createUser('me@example.com');
    const other = await createUser('other@example.com');
    const response = await app.inject({ url: `/api/v1/users/${other}`, headers: bearer(me) });

    expect(response.statusCode).toBe(404);
  });

  it('should reject a refresh token as an access token', async () => {
    const userId = await createUser('auth@example.com');
    const token = app.jwt.refresh.sign({
      sub: String(userId), jti: randomUUID(), familyId: randomUUID(),
    });
    const response = await app.inject({
      url: `/api/v1/users/${userId}`,
      headers: { authorization: `Bearer ${token}` },
    });

    expect(response.statusCode).toBe(401);
  });
});
```

> **`@fastify/jwt` plugin 설정**(secret, expiresIn, access/refresh token 전략)과 **함께 고정할 요청 목록**(refresh 재사용, 429 등)은 [./security.md](./security.md#확인할-요청)에 정식 정의가 있다.

## 테스트 Setup/Teardown

### 생명주기

* **`app.ready()`** — 모든 plugin의 등록이 완료될 때까지 대기. `inject()` 전에 반드시 호출
* **`app.close()`** — `onClose` hook이 실행되며 DB pool, Redis 등 리소스 정리
* **beforeEach로 격리** — 각 테스트가 독립적으로 실행되도록 DB를 clean

### Test DB 설정

테스트는 DB를 비우므로, 테스트용이라고 확인된 DB가 아니면 시작하지 않는다.

```typescript
// test/test-db.ts
export function assertTestDatabaseUrl(url: string | undefined): string {
  // DATABASE_URL로 대신하지 않는다. 설정을 빠뜨린 날 개발 DB가 비워진다
  if (!url) throw new Error('TEST_DATABASE_URL is not set.');

  const dbName = new URL(url).pathname.slice(1);
  if (!dbName.endsWith('_test')) {
    throw new Error(`Refusing to run tests against "${dbName}": name must end with _test.`);
  }
  return url;
}

export const testDatabaseUrl = () => assertTestDatabaseUrl(process.env.TEST_DATABASE_URL);
```

```typescript
// test/global-setup.ts — 전체 테스트 전에 한 번 migration 적용
import { Pool } from 'pg';
import { drizzle } from 'drizzle-orm/node-postgres';
import { migrate } from 'drizzle-orm/node-postgres/migrator';
import { testDatabaseUrl } from './test-db.js';

export default async function setup() {
  const pool = new Pool({ connectionString: testDatabaseUrl() });
  try {
    await migrate(drizzle(pool), { migrationsFolder: './drizzle' });
  } finally {
    await pool.end();
  }
}
```

통합 테스트의 vitest 설정에는 `globalSetup: './test/global-setup.ts'`와 `fileParallelism: false`를 넣는다. 테스트 파일이 같은 DB를 함께 쓰므로 병렬로 돌리면 서로의 데이터를 지운다.

> **Test Doubles 전략**(Stub/Mock/Spy/Fake)과 **외부 서비스 Mocking 원칙**은 [../testing.md](../testing.md#4-test-doubles-전략)에 정식 정의가 있다.

## Related

- [../testing.md](../testing.md) — 테스트 피라미드, Unit Testing, Test Doubles 전략
- [./architecture.md](./architecture.md) — `buildApp` factory 패턴, Fastify Plugin 아키텍처
- [./api-design.md](./api-design.md) — Route plugin 구조 (테스트 대상)
- [./security.md](./security.md) — `@fastify/jwt` 기반 토큰 발급
- [./error-handling.md](./error-handling.md) — 에러 응답 검증 (statusCode, type 확인)
