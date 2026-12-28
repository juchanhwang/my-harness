# Fastify Security

> 이 파일은 **Fastify** 전용 구현을 다룬다. `fastify`와 `@fastify/jwt`에는 인증·검증 우회 권고가 나온 적이 있으므로, 기존 프로젝트라면 먼저 패키지 매니저의 `audit`으로 설치된 버전을 점검한다.
> Framework-agnostic 보안 이론(JWT 구조, RBAC vs ABAC, password hashing 원칙, CSRF/XSS/SQL injection 방어, Rate Limiting 전략)은 [../security.md](../security.md)를 참조하라.

## 목차

1. [Authentication via @fastify/jwt](#authentication-via-fastifyjwt)
2. [Refresh Token 회전과 폐기](#refresh-token-회전과-폐기)
3. [Decorator 기반 authenticate/authorize](#decorator-기반-authenticateauthorize)
4. [Route에 인증 적용](#route에-인증-적용)
5. [@fastify/rate-limit](#fastifyrate-limit)
6. [@fastify/cors](#fastifycors)
7. [@fastify/helmet](#fastifyhelmet)
8. [확인할 요청](#확인할-요청)
9. [Related](#related)

아래 예시는 이어지는 한 벌의 코드다. 비밀값과 허용 origin은 plugin 옵션으로 받고, 환경 변수는 `server.ts`에서만 읽는다([./architecture.md](./architecture.md#plugin-등록-순서)).

## Authentication via @fastify/jwt

`@fastify/jwt`를 `namespace`로 두 번 등록해 access와 refresh의 **키를 나눈다**. 키가 같으면 7일짜리 refresh token이 access token으로 통과한다.

```typescript
// plugins/auth.ts
import fp from 'fastify-plugin';
import fastifyCookie from '@fastify/cookie';
import fastifyJwt, { type JwtVerifyFunction } from '@fastify/jwt';
import type { FastifyRequest } from 'fastify';
import { UnauthorizedError } from '../errors/http.js';

export type Role = 'user' | 'admin' | 'super_admin';
export interface AccessClaims { sub: string; role: Role }
export interface RefreshClaims { sub: string; jti: string; familyId: string }

const ISSUER = 'https://api.example.com';
const AUDIENCE = 'https://app.example.com';

export default fp<{ accessSecret: string; refreshSecret: string }>(async function authPlugin(fastify, options) {
  await fastify.register(fastifyCookie);

  await fastify.register(fastifyJwt, {
    namespace: 'access',
    secret: options.accessSecret,
    sign: { algorithm: 'HS256', expiresIn: '15m', iss: ISSUER, aud: AUDIENCE },
    verify: {
      algorithms: ['HS256'], // 토큰 header의 alg를 믿지 않는다
      allowedIss: ISSUER,
      allowedAud: AUDIENCE,
      requiredClaims: ['sub', 'exp', 'iss', 'aud'], // 없으면 allowedIss·allowedAud가 claim 없는 토큰을 통과시킨다
    },
  });
  await fastify.register(fastifyJwt, {
    namespace: 'refresh',
    secret: options.refreshSecret,
    sign: { algorithm: 'HS256', expiresIn: '7d', iss: ISSUER, aud: ISSUER },
    verify: {
      algorithms: ['HS256'],
      allowedIss: ISSUER,
      allowedAud: ISSUER,
      requiredClaims: ['sub', 'exp', 'iss', 'aud', 'jti', 'familyId'],
    },
  });

  // throw로 끝낸다. reply.send()만 하고 return하지 않으면 401을 보낸 뒤에도 handler가 실행될 수 있다
  fastify.decorate('authenticate', async (request: FastifyRequest) => {
    try {
      await request.accessJwtVerify();
    } catch (cause) {
      throw new UnauthorizedError('Invalid or expired access token.', { cause });
    }
  });
}, { name: 'auth-plugin' });

declare module '@fastify/jwt' {
  interface FastifyJWT {
    namespaces: 'access' | 'refresh';
    payload: AccessClaims | RefreshClaims;
    user: AccessClaims; // request.user — 사용자 ID는 request.user.sub
  }
}

declare module 'fastify' {
  interface FastifyInstance {
    authenticate: (request: FastifyRequest) => Promise<void>;
  }
  interface FastifyRequest {
    accessJwtVerify: JwtVerifyFunction;
  }
}
```

> **Access Token + Refresh Token 패턴 설계 이유**(짧은 만료, httpOnly 쿠키, 폐기)는 [../security.md](../security.md#1-authentication-jwt)에 정식 정의가 있다.

## Refresh Token 회전과 폐기

로그인 한 번이 `auth_sessions` 행 하나(family)다. 원칙은 [../security.md](../security.md#세션-폐기)에 정식 정의가 있다.

```typescript
// db/schema/auth-session.ts
import { index, integer, pgTable, timestamp, uuid } from 'drizzle-orm/pg-core';
import { users } from './user.js'; // passwordHash와 role(기본값 'user') 컬럼이 있어야 한다

export const authSessions = pgTable('auth_sessions', {
  familyId: uuid('family_id').primaryKey(),
  userId: integer('user_id').notNull().references(() => users.id, { onDelete: 'cascade' }),
  currentJti: uuid('current_jti').notNull(),
  previousJti: uuid('previous_jti'), // 첫 회전 전에는 null
  rotatedAt: timestamp('rotated_at', { withTimezone: true }),
  expiresAt: timestamp('expires_at', { withTimezone: true }).notNull(), // 회전해도 늘리지 않는다(절대 만료)
  revokedAt: timestamp('revoked_at', { withTimezone: true }),
}, (table) => [index('idx_auth_sessions_user_id').on(table.userId)]);
```

```typescript
// services/session.service.ts
import { randomUUID } from 'node:crypto';
import { and, eq, gt, isNull, sql } from 'drizzle-orm';
import { authSessions } from '../db/schema/index.js';
// DbExecutor = Pick<DrizzleDB, 'select' | 'insert' | 'update' | 'delete'> — db와 tx를 모두 받는다
import type { DbExecutor, DrizzleDB } from '../db/types.js';

export const REFRESH_TTL_SECONDS = 7 * 24 * 60 * 60;

export class SessionService {
  constructor(private readonly db: DrizzleDB) {}

  async start(userId: number) {
    const session = { familyId: randomUUID(), currentJti: randomUUID(), userId };
    const expiresAt = new Date(Date.now() + REFRESH_TTL_SECONDS * 1000);
    await this.db.insert(authSessions).values({ ...session, expiresAt });
    return session;
  }

  // 확인과 교체를 UPDATE 하나로 한다. SELECT 후 UPDATE로 나누면 동시에 온 두 요청이 모두 통과한다
  async rotate(familyId: string, jti: string) {
    const isAlive = and(
      eq(authSessions.familyId, familyId),
      isNull(authSessions.revokedAt),
      gt(authSessions.expiresAt, sql`now()`),
    );
    const [rotated] = await this.db
      .update(authSessions)
      .set({ currentJti: randomUUID(), previousJti: jti, rotatedAt: sql`now()` })
      .where(and(isAlive, eq(authSessions.currentJti, jti)))
      .returning();
    if (rotated) return rotated;

    // 방금 회전된 직전 토큰 = 함께 보낸 탭이나 응답을 놓친 재시도. 회전하지 않고 현재 토큰을 다시 준다
    const [current] = await this.db.select().from(authSessions).where(and(
      isAlive,
      eq(authSessions.previousJti, jti),
      gt(authSessions.rotatedAt, sql`now() - interval '10 seconds'`),
    ));
    if (!current) await this.revoke(familyId); // 서명은 맞는데 더 오래됐다 = 이미 쓴 토큰
    return current;
  }

  async revoke(familyId: string) {
    await this.db.update(authSessions).set({ revokedAt: sql`now()` })
      .where(and(eq(authSessions.familyId, familyId), isNull(authSessions.revokedAt)));
  }

  // 비밀번호 변경·계정 정지. 비밀번호 UPDATE와 같은 트랜잭션(tx)에서 부른다
  async revokeAll(userId: number, executor: DbExecutor = this.db) {
    await executor.update(authSessions).set({ revokedAt: sql`now()` })
      .where(and(eq(authSessions.userId, userId), isNull(authSessions.revokedAt)));
  }
}
```

### Refresh Token via httpOnly Cookie

```typescript
// routes/auth/handler.ts
import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify';
import { UnauthorizedError } from '../../errors/http.js';
import type { RefreshClaims, Role } from '../../plugins/auth.js';
import { REFRESH_TTL_SECONDS } from '../../services/session.service.js';

const REFRESH_COOKIE = {
  httpOnly: true,     // JavaScript 접근 불가 (XSS로 읽을 수 없다)
  secure: true,       // HTTPS만
  sameSite: 'strict',
  // refresh와 logout을 모두 포함하는 경로. '/auth/refresh'로 좁히면 logout에 쿠키가 실리지 않아 폐기할 수 없다
  path: '/api/v1/auth',
  maxAge: REFRESH_TTL_SECONDS,
} as const;

function issueTokens(
  reply: FastifyReply,
  user: { id: number; role: Role },
  session: { familyId: string; currentJti: string },
) {
  const { jwt } = reply.server;
  const sub = String(user.id); // RFC 7519: sub는 문자열
  const refreshToken = jwt.refresh.sign({ sub, jti: session.currentJti, familyId: session.familyId });

  reply.setCookie('refreshToken', refreshToken, REFRESH_COOKIE);
  return { accessToken: jwt.access.sign({ sub, role: user.role }) };
}

// 서명·만료만 확인한다. 아직 쓸 수 있는 토큰인지는 SessionService가 판단한다
function readRefreshClaims(server: FastifyInstance, token: string | undefined) {
  if (!token) return undefined;
  try {
    return server.jwt.refresh.verify<RefreshClaims>(token);
  } catch {
    return undefined;
  }
}

export async function login(
  request: FastifyRequest<{ Body: { email: string; password: string } }>,
  reply: FastifyReply,
) {
  const { userService, sessionService } = request.server;

  // 없는 계정이어도 더미 해시를 검증해 응답 시간으로 가입 여부가 드러나지 않게 한다
  const user = await userService.verifyCredentials(request.body.email, request.body.password);
  if (!user) throw new UnauthorizedError('Invalid credentials.');

  // 새 쿠키가 덮어쓸 세션. 남겨 두면 쓰는 사람 없이 만료까지 유효하다
  const previous = readRefreshClaims(request.server, request.cookies.refreshToken);
  if (previous) await sessionService.revoke(previous.familyId);

  return issueTokens(reply, user, await sessionService.start(user.id));
}

export async function refresh(request: FastifyRequest, reply: FastifyReply) {
  const { userService, sessionService } = request.server;

  const claims = readRefreshClaims(request.server, request.cookies.refreshToken);
  const session = claims && (await sessionService.rotate(claims.familyId, claims.jti));

  // role을 토큰에서 베끼지 않고 다시 읽어 권한 변경·탈퇴를 반영한다
  const user = session && (await userService.findById(session.userId));
  if (!user) throw new UnauthorizedError('Invalid refresh token.');

  return issueTokens(reply, user, session);
}

export async function logout(request: FastifyRequest, reply: FastifyReply) {
  const claims = readRefreshClaims(request.server, request.cookies.refreshToken);
  if (claims) await request.server.sessionService.revoke(claims.familyId);

  // path가 발급할 때와 다르면 브라우저가 쿠키를 지우지 않는다
  return reply.clearCookie('refreshToken', REFRESH_COOKIE).code(204).send();
}
```

* **비밀번호 변경** — `db.transaction` 안에서 비밀번호 `UPDATE`와 `sessionService.revokeAll(userId, tx)`를 함께 실행한다
* **동시 refresh** — 탭 여러 개가 같은 토큰을 보내도 회전은 한 번이고 모두 같은 새 토큰을 받는다. 클라이언트가 탭끼리 순서를 맞추지 않아도 된다. 10초가 지나 다시 오면 재사용으로 잡혀 로그아웃된다
* **이미 나간 access token**은 최대 15분 유효하다. 즉시 막아야 하는 서비스는 `authenticate`에서 세션도 조회한다

## Decorator 기반 authenticate/authorize

RBAC(Role-Based Access Control)을 `fastify.decorate`로 등록하여 route preHandler에서 재사용한다.

```typescript
// plugins/authorize.ts
import fp from 'fastify-plugin';
import type { FastifyRequest } from 'fastify';
import { ForbiddenError } from '../errors/http.js';
import type { Role } from './auth.js';

const ROLE_HIERARCHY: Record<string, number> = {
  user: 1,
  admin: 2,
  super_admin: 3,
};

export default fp<{ allowedOrigins: string[] }>(async function authorizePlugin(fastify, { allowedOrigins }) {
  fastify.decorate('authorize', (requiredRole: Role) => {
    return async (request: FastifyRequest) => {
      const userRole = request.user.role;

      if ((ROLE_HIERARCHY[userRole] ?? 0) < (ROLE_HIERARCHY[requiredRole] ?? Infinity)) {
        throw new ForbiddenError(`Role '${requiredRole}' required.`);
      }
    };
  });

  // 쿠키로 인증하는 경로(refresh·logout)의 CSRF 방어. 브라우저는 POST에 Origin을 붙인다
  fastify.decorate('requireTrustedOrigin', async (request: FastifyRequest) => {
    const { origin } = request.headers;
    if (!origin || !allowedOrigins.includes(origin)) throw new ForbiddenError('Untrusted origin.');
  });
}, { name: 'authorize-plugin', dependencies: ['auth-plugin'] });

declare module 'fastify' {
  interface FastifyInstance {
    authorize: (requiredRole: Role) => (request: FastifyRequest) => Promise<void>;
    requireTrustedOrigin: (request: FastifyRequest) => Promise<void>;
  }
}
```

> **RBAC vs ABAC 선택 기준**과 **Resource-level Authorization** 이론은 [../security.md](../security.md#2-authorization-rbac)에 정식 정의가 있다.

## Route에 인증 적용

```typescript
// routes/users/index.ts
export default async function userRoutes(fastify: FastifyInstance) {
  // 인증 필요
  fastify.get('/me', { preHandler: [fastify.authenticate] }, getProfile);

  // 인증 + 관리자 권한
  fastify.get('/', {
    preHandler: [fastify.authenticate, fastify.authorize('admin')],
  }, listUsers);
}
```

인증은 `onRequest`가 아니라 `preHandler`에 둔다. 라우트의 `onRequest`에서 401을 던지면 전역 rate limit이 뒤로 밀려, 틀린 토큰을 무제한으로 시도할 수 있다. 역할 검사만으로는 남의 데이터를 막지 못하므로 `/:id` 라우트에는 소유권 조건도 넣는다([../security.md](../security.md#resource-level-authorization)).

## @fastify/rate-limit

`@fastify/rate-limit` plugin으로 라우트 단위 rate limiting을 구현한다.

> **Rate Limiting SSOT**: 이 섹션은 **애플리케이션 레벨 rate limit** (`@fastify/rate-limit`)을 다룬다. 인프라 레벨(Nginx `limit_req`, API Gateway, Cloudflare)은 [../system-design.md](../system-design.md#reverse-proxy-nginx)에서, **전략 이론**(Fixed window, Sliding window, Token bucket)은 [../security.md](../security.md#4-rate-limiting)에서 다룬다.

```typescript
// plugins/rate-limit.ts
import fp from 'fastify-plugin';
import rateLimit from '@fastify/rate-limit';
import type { Redis } from 'ioredis';
import { RateLimitError } from '../errors/http.js';

export default fp<{ redis?: Redis }>(async function rateLimitPlugin(fastify, { redis }) {
  await fastify.register(rateLimit, {
    max: 100, // 분당 100회
    timeWindow: '1 minute',
    redis, // 인스턴스가 둘 이상이면 필수. 없으면 프로세스마다 따로 센다
    skipOnError: true, // Redis 장애로 전체 API가 멈추지 않게 한다
    // keyGenerator는 지정하지 않는다. request.ip로 덮어쓰면 IPv6를 /64로 묶는 기본 동작이 사라진다
    errorResponseBuilder: (_request, context) => new RateLimitError(Math.ceil(context.ttl / 1000)),
  });
}, { name: 'rate-limit-plugin' });
```

로그인은 **IP**, **이메일+IP**, **이메일** 세 가지로 센다. 각각의 이유는 [../security.md](../security.md#사용-패턴)에 있다.

```typescript
// routes/auth/index.ts
import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify';
import { normalizeIP } from '@fastify/rate-limit';
import { RateLimitError } from '../../errors/http.js';
import { login, logout, refresh } from './handler.js';
import { loginSchema } from './schema.js';

// 계정을 조회할 때와 똑같이 정규화한다. 대소문자만 바꿔 제한을 피할 수 없게 한다
const accountKey = (request: FastifyRequest) =>
  `login:${(request.body as { email: string }).email.trim().toLowerCase()}`;

export default async function authRoutes(fastify: FastifyInstance) {
  const accountLimits = [
    fastify.createRateLimit({
      max: 5,
      timeWindow: '15 minutes',
      skipOnError: false, // 카운터를 읽지 못하면 로그인을 막는다
      keyGenerator: (request) => `${accountKey(request)}|${normalizeIP(request.ip)}`,
    }),
    fastify.createRateLimit({
      max: 100,
      timeWindow: '1 hour', // 길게 잡으면 남의 계정을 그만큼 오래 잠글 수 있다
      skipOnError: false,
      keyGenerator: accountKey,
    }),
  ];

  const limitByAccount = async (request: FastifyRequest, reply: FastifyReply) => {
    for (const check of accountLimits) {
      const limit = await check(request);
      if (!limit.isAllowed && limit.isExceeded) {
        reply.header('retry-after', limit.ttlInSeconds);
        throw new RateLimitError(limit.ttlInSeconds);
      }
    }
  };

  // 성공한 로그인은 세지 않는다. 먼저 세고 돌려줘야 동시에 온 시도가 한도를 넘지 못한다
  // @fastify/rate-limit 11.3 미만은 refund를 오류 없이 무시하고 한 번 더 센다
  const refundOnSuccess = async (request: FastifyRequest, reply: FastifyReply) => {
    if (reply.statusCode !== 200) return;
    await Promise.all(accountLimits.map((check) => check(request, { refund: true })));
  };

  fastify.post<{ Body: { email: string; password: string } }>('/login', {
    schema: loginSchema,
    config: { rateLimit: { max: 20, timeWindow: '15 minutes' } }, // IP 기준. onRequest에서 센다
    preHandler: limitByAccount, // onRequest에는 아직 body가 없다
    onResponse: refundOnSuccess,
  }, login);

  fastify.post('/refresh', { preHandler: fastify.requireTrustedOrigin }, refresh);
  fastify.post('/logout', { preHandler: fastify.requireTrustedOrigin }, logout);
}
```

한 라우트에 제한을 겹칠 때는 `createRateLimit`을 쓴다. `config.rateLimit`과 `fastify.rateLimit()`은 요청당 한 번만 세어 뒤의 것이 무시된다.

### 프록시 뒤의 `request.ip`

LB나 리버스 프록시 뒤에서는 `trustProxy`가 없으면 모든 사용자가 프록시 IP 하나로 묶인다. 프록시의 CIDR을 지정한다.

```typescript
const app = Fastify({ trustProxy: ['10.0.0.0/8'] });
```

`true`는 클라이언트가 보낸 `X-Forwarded-For`까지 믿어 헤더만 바꾸면 제한을 피할 수 있다. 숫자(hop 수)는 보안 문제로 비활성화되어 아무 프록시도 믿지 않는다([GHSA-3m5p](https://github.com/fastify/fastify/security/advisories/GHSA-3m5p-2c4r-xxw2)).

## @fastify/cors

`@fastify/cors` plugin으로 CORS preflight/response 헤더를 관리한다.

```typescript
import cors from '@fastify/cors';

await fastify.register(cors, {
  origin: allowedOrigins, // ['https://app.example.com']. requireTrustedOrigin과 같은 목록
  credentials: true,  // 쿠키 허용
  methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'], // 기본값은 GET·HEAD·POST뿐
  allowedHeaders: ['Content-Type', 'Authorization'],
  maxAge: 86400,       // Preflight 캐시 24시간
});
```

> **CORS 원칙**(whitelist only, credentials 주의점), **SameSite 쿠키와 CSRF 방어 관계**는 [../security.md](../security.md#5-cors-csrf-xss-방어)에 정식 정의가 있다.

## @fastify/helmet

`@fastify/helmet` plugin으로 보안 관련 HTTP 헤더(CSP, HSTS, X-Frame-Options 등)를 설정한다.

```typescript
import helmet from '@fastify/helmet';

// Content Security Policy 등 보안 헤더 설정
await fastify.register(helmet, {
  contentSecurityPolicy: {
    directives: {
      defaultSrc: ["'self'"],
      scriptSrc: ["'self'"],
      styleSrc: ["'self'", "'unsafe-inline'"],
      imgSrc: ["'self'", 'data:', 'https:'],
    },
  },
});
```

## 확인할 요청

`app.inject()` 테스트로 고정한다([./testing.md](./testing.md#인증-토큰-발급-테스트)).

| 요청 | 기대 |
|---|---|
| 보호 라우트에 토큰 없음 · refresh token · `alg: none` | 401 |
| 두 번 회전한 refresh나 10초가 지난 직전 refresh(`rotated_at`을 과거로 옮긴다), 그 뒤 같은 family의 최신 refresh, 로그아웃한 refresh | 모두 401 |
| 같은 refresh를 동시에 여러 번 | 모두 200, 새 `jti`는 하나. 그 토큰으로 다시 refresh해도 200 |
| 이전 쿠키를 가진 채 로그인한 뒤 이전 refresh / 다른 기기의 refresh | 401 / 200 |
| `admin` 라우트를 `user` / `super_admin`으로 | 403 / 200 |
| 남의 리소스 `/:id` | 404 |
| 같은 이메일·IP로 5번 틀린 뒤 6번째 로그인 (비밀번호가 맞거나 이메일 대소문자를 바꿔도) / 다른 IP의 본인 | 429 / 200 |

## Related

- [../security.md](../security.md) — 인증/인가 이론, JWT 구조, Password hashing, CSRF/XSS 방어, SSRF·웹훅·업로드
- [./architecture.md](./architecture.md) — Plugin 등록 순서 (Utility layer)
- [./api-design.md](./api-design.md) — JSON Schema validation (1차 방어)
- [./error-handling.md](./error-handling.md) — `UnauthorizedError`, `ForbiddenError` 응답 처리
- [../system-design.md](../system-design.md) — 인프라 레벨 Rate Limiting, WAF
