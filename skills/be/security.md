# Security

## 목차

1. [Authentication (JWT)](#1-authentication-jwt)
2. [Authorization (RBAC)](#2-authorization-rbac)
3. [Input Validation](#3-input-validation)
4. [Rate Limiting](#4-rate-limiting)
5. [CORS, CSRF, XSS 방어](#5-cors-csrf-xss-방어)
6. [Secrets 관리](#6-secrets-관리)
7. [SSRF 방어](#7-ssrf-방어)
8. [웹훅 서명 검증](#8-웹훅-서명-검증)
9. [파일 업로드](#9-파일-업로드)
10. [의존성 공급망](#10-의존성-공급망)
11. [핵심 원칙 요약](#11-핵심-원칙-요약)

## 1. Authentication (JWT)

### Access Token + Refresh Token Pattern

두 종류의 토큰을 함께 사용하여 **보안과 UX의 균형**을 맞춘다.

| 토큰 | 수명 | 저장 위치 | 용도 |
|------|------|----------|------|
| **Access Token** | 짧음 (15분) | 메모리 (localStorage 금지 — XSS로 읽힌다) | 매 요청 인증 |
| **Refresh Token** | 김 (7일) | httpOnly Cookie | Access Token 재발급 |

### 원칙

* **Access Token은 짧게** — 탈취되어도 피해 최소화
* **Refresh Token은 httpOnly Cookie** — JavaScript에서 접근 불가 (XSS 방어). 쿠키 `path`에는 로그아웃 경로도 포함한다. 빠지면 로그아웃 요청에 쿠키가 실리지 않아 폐기할 수 없다
* **SameSite=Strict** — CSRF의 1차 방어. 5절의 Origin 검사를 함께 둔다
* **Refresh Token 회전(rotation)** — 재발급 시 이전 refresh token 폐기

### 세션 폐기

JWT는 서명만으로는 취소할 수 없으므로 refresh token의 상태를 서버에 둔다([RFC 9700 §4.14.2](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14.2)).

* **저장** — 로그인 한 번을 DB 행 하나(family)로 저장하고, 유효한 토큰을 `current_jti` 하나로 제한한다. 토큰 원문은 저장하지 않는다
* **원자적 소비** — `current_jti`를 조건으로 건 `UPDATE` 한 문장으로 확인과 교체를 함께 하고, `previous_jti`와 `rotated_at`도 남긴다. `SELECT` 뒤 `UPDATE`면 동시에 온 두 요청이 모두 성공한다
* **직전 토큰은 10초 동안 허용** — 탭 여러 개가 함께 refresh하거나 응답을 받기 전에 새로고침하면 정상 사용자도 직전 토큰을 다시 보낸다. 회전 뒤 10초 안이면 다시 회전하지 않고 현재 토큰을 다시 준다. 거절만 하면 응답을 놓친 브라우저는 새 토큰을 받을 길이 없다. 훔친 직전 토큰도 이 동안은 통하므로 더 늘리지 않는다
* **재사용 감지** — 10초가 지난 직전 토큰과 그보다 오래된 토큰은 이미 쓴 토큰이다. 누가 훔쳤는지 알 수 없으므로 family 전체를 폐기한다
* **폐기 시점** — 로그아웃은 그 family, 비밀번호 변경·계정 정지는 그 사용자의 모든 family. 비밀번호 변경과 폐기는 한 트랜잭션에서 한다. 로그인에 성공하면 요청에 실린 이전 refresh 쿠키의 family도 폐기한다. 새 쿠키가 덮어써 쓰는 사람이 없는데 만료까지 유효하기 때문이다

구현: [fastify/security.md](fastify/security.md#refresh-token-회전과-폐기), [nestjs/security.md](nestjs/security.md#refresh-회전과-로그아웃)

### JWT 구조

```
<header>.<payload>.<signature>
```

* **Header**: 알고리즘(HS256, RS256), 타입(JWT)
* **Payload**: `sub`(subject, 사용자 ID), `iss`, `aud`, `iat`(issued at), `exp`(expiration), custom claims(`role`). 서명일 뿐 암호화가 아니므로 비밀을 넣지 않는다
* **Signature**: `HMAC(header.payload, secret)` 또는 `RSA(header.payload, privateKey)`

### 알고리즘 선택

* **HS256** (symmetric) — 단일 서비스, 간단
* **RS256** (asymmetric) — 다중 서비스가 공개키로 검증, 더 안전

### JWT 키 관리

* **알고리즘 고정** — 검증할 때 허용 알고리즘을 직접 지정한다. 토큰 header의 `alg`를 믿으면 공격자가 검증 방식을 고른다
* **용도별 키 분리** — access와 refresh에 다른 키를 쓴다. 키가 같으면 7일짜리 refresh가 access로 통과한다. HS256 키는 무작위 32바이트 이상
* **`iss`·`aud`·`exp` 필수** — 값이 맞는지와 함께 claim이 **있는지**도 검사한다. 없으면 통과시키는 라이브러리가 있다
* **회전** — header에 `kid`를 넣고, 새 키로 서명하면서 이전 키는 토큰 최대 수명 동안 검증에만 남긴다. 유출됐다면 이전 키를 바로 없애 모든 토큰을 무효로 만든다

> **Fastify 구현**(`@fastify/jwt` plugin, decorator 기반 authenticate, httpOnly cookie 설정, refresh handler)은 [fastify/security.md](fastify/security.md#authentication-via-fastifyjwt)에, **NestJS 구현**은 [nestjs/security.md](nestjs/security.md)에 정식 정의가 있다.
> 이 파일은 framework 중립 인증 이론에 집중한다.

### Password Hashing (Argon2)

```typescript
import { hash, verify } from '@node-rs/argon2';

// Argon2id — bcrypt보다 안전 (메모리 하드)
const ARGON2_OPTIONS = {
  memoryCost: 65536,  // 64MB
  timeCost: 3,
  parallelism: 4,
};

async function hashPassword(password: string): Promise<string> {
  return hash(password, ARGON2_OPTIONS);
}

async function verifyPassword(hash: string, password: string): Promise<boolean> {
  return verify(hash, password, ARGON2_OPTIONS);
}
```

**왜 Argon2id인가**:
* OWASP 권장 — bcrypt보다 GPU/ASIC 공격에 강함
* 메모리 하드 (memory-hard) — 병렬 attack 비용 증가
* Password Hashing Competition 2015 우승자

## 2. Authorization (RBAC)

### Role-Based Access Control

사용자에게 **역할(role)**을 부여하고, 역할별로 권한을 정의한다.

```typescript
// 역할 계층 정의
const ROLE_HIERARCHY: Record<string, number> = {
  user: 1,
  admin: 2,
  super_admin: 3,
};

// 권한 검사 함수 (framework-agnostic)
function hasRequiredRole(userRole: string, requiredRole: string): boolean {
  return (ROLE_HIERARCHY[userRole] ?? 0) >= (ROLE_HIERARCHY[requiredRole] ?? Infinity);
}
```

### RBAC vs ABAC

| 모델 | 특징 | 적합 상황 |
|------|------|----------|
| **RBAC** (Role-Based) | 역할에 권한 부여 | 대부분의 SaaS |
| **ABAC** (Attribute-Based) | 속성(시간, 위치, 리소스) 기반 동적 판단 | 복잡한 정책이 필요한 엔터프라이즈 |

### Resource-level Authorization

역할 외에도 **리소스 소유권**을 검증해야 한다. 예: 자신의 프로필만 수정 가능.

```typescript
// framework-agnostic 로직
function canModifyProfile(currentUser: { id: number; role: string }, targetId: number): boolean {
  return currentUser.id === targetId || hasRequiredRole(currentUser.role, 'admin'); // super_admin도 통과
}
```

ID로 찾는 리소스는 **소유자 조건을 쿼리에 넣는다**. 로그인만 확인하면 URL의 ID를 바꿔 남의 주문을 볼 수 있고, 조회한 뒤 비교하는 방식은 한 경로만 빠뜨려도 뚫린다.

```typescript
// userId는 검증된 토큰에서만 얻는다. body·query·일반 헤더의 사용자·테넌트 ID는 믿지 않는다
const [order] = await db.select().from(orders)
  .where(and(eq(orders.id, orderId), eq(orders.userId, userId)));

if (!order) throw new NotFoundError('Order', orderId); // 403이면 그 ID가 있다는 사실을 알려 준다
```

수정·삭제도 같은 조건을 `UPDATE`·`DELETE`에 넣고, 영향받은 행이 0이면 404로 응답한다.

> **Fastify decorator 기반 authorize 구현**(`fastify.decorate('authorize', ...)`, preHandler 패턴)은 [fastify/security.md](fastify/security.md#decorator-기반-authenticateauthorize)에 정식 정의가 있다.

## 3. Input Validation

### 2단계 검증 전략

| 단계 | 도구 | 목적 |
|------|------|------|
| **1차: 구조 검증** | JSON Schema (Fastify built-in) | 타입, 필수 필드, 포맷, 범위 |
| **2차: 비즈니스 검증** | Zod | 계좌 동일성, 잔고 확인 등 |

### JSON Schema 예제 (framework-agnostic 표준)

```typescript
const createUserSchema = {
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
};
```

`additionalProperties: false`는 **스키마에 없는 필드가 handler까지 오지 않게** 하여 mass assignment 취약점을 방지한다. JSON Schema 표준대로면 거부지만, Fastify 기본값은 거부하지 않고 조용히 제거한다(거부하려면 `ajv.customOptions.removeAdditional: false`).

### Zod (2차: 비즈니스 로직 검증)

```typescript
import { z } from 'zod';

const transferSchema = z.object({
  fromAccountId: z.uuid(), // RFC 9562 기준 검사. 형식(8-4-4-4-12)만 보면 되는 ID는 z.guid()
  toAccountId: z.uuid(),
  amount: z.number().positive().max(10_000_000),
}).refine(
  (data) => data.fromAccountId !== data.toAccountId,
  { error: 'Cannot transfer to the same account' } // Zod 4: message 파라미터는 deprecated
);
```

### SQL Injection 방어

```typescript
// ✅ 항상 parameterized query 사용
const user = await db.select().from(users).where(eq(users.email, email));

// ✅ Raw SQL도 template tag 사용
const result = await db.execute(sql`
  SELECT * FROM users WHERE email = ${email} AND status = ${status}
`);

// ❌ 절대 string interpolation 사용 금지
// const result = await db.execute(`SELECT * FROM users WHERE email = '${email}'`);
```

## 4. Rate Limiting

> **Rate Limiting SSOT**: 이 파일은 **애플리케이션 레벨 rate limit 전략**과 **이론**(Fixed window, Sliding window, Token bucket)을 다룬다. Fastify plugin 구현은 [fastify/security.md](fastify/security.md#fastifyrate-limit)에 있다. 인프라 레벨(Nginx `limit_req`, API Gateway, Cloudflare)은 [system-design.md](system-design.md#reverse-proxy-nginx)에서 다룬다.

### 알고리즘 비교

| 알고리즘 | 특징 | 정확도 | 비용 |
|---------|------|--------|------|
| **Fixed Window** | 시간 구간별 카운터 | 낮음 (경계 문제) | 저렴 |
| **Sliding Window** | 시간 기반 sliding | 높음 | 중간 |
| **Token Bucket** | 토큰 소비 + refill | 높음 (burst 허용) | 중간 |
| **Leaky Bucket** | 일정 속도로 처리 | 높음 (smoothing) | 중간 |

### 사용 패턴

* **전역 rate limit**: IP 기반, 분당 100회. IPv6는 /64로 묶는다. 한 사용자가 주소를 거의 무제한으로 바꿀 수 있다
* **로그인 rate limit**: 정규화(trim·소문자)한 이메일+IP로 15분에 5회. 여러 IP로 나눈 추측은 이메일만 세는 큰 한도(1시간 100회)로, 여러 계정을 훑는 공격은 IP 한도로 막는다
* **계정 잠금 악용**: 이메일만 세는 한도는 작거나 창이 길수록 남의 계정을 일부러 잠그기 쉽다. 1시간 100회면 IP 하나(시간당 20회 정도)로는 채울 수 없고, 채워져도 1시간 안에 풀린다. 한도를 넘으면 알리고, 한도를 낮추는 대신 CAPTCHA나 이메일 확인 같은 추가 검증을 요구한다
* **결제/민감 API**: 사용자 기반, 엄격하게
* **프록시 뒤**: 믿을 프록시의 CIDR을 지정해 실제 클라이언트 IP를 얻는다. 모든 `X-Forwarded-For`를 믿으면 헤더만 바꿔 제한을 피한다

### Multi-instance 환경

단일 인스턴스에서는 in-memory 카운터로 충분하지만, **여러 인스턴스가 있으면 Redis 등 공유 저장소**가 필요하다. 그렇지 않으면 각 인스턴스가 독립적으로 카운트하여 실질 제한이 `max × instance_count`가 된다.

## 5. CORS, CSRF, XSS 방어

### CORS 원칙

* **Whitelist only** — `origin: '*'` 절대 금지
* **credentials: true** 사용 시 `origin`은 정확한 URL이어야 함 (`*` 불가)
* **methods/allowedHeaders** 최소화
* **maxAge** — preflight 캐시로 불필요한 요청 감소

### CSRF 방어

**SameSite=Strict 쿠키**는 1차 방어일 뿐 [CSRF 방어를 대신하지 않는다](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html). 같은 사이트의 다른 서브도메인에서 온 요청에는 쿠키가 실린다. 쿠키로 인증하는 상태 변경 경로에는 `Origin`을 허용 목록과 비교하는 검사나 CSRF 토큰을 더한다. `Authorization` 헤더로만 인증하는 경로는 브라우저가 자동으로 붙이지 않으므로 대상이 아니다.

* `SameSite=Strict` — 외부 사이트에서 발생한 요청에 쿠키 전송 안 됨
* `SameSite=Lax` — top-level navigation(a 태그)은 허용. Chromium만 기본값이므로 항상 직접 지정한다
* `SameSite=None; Secure` — cross-site 요청에 쿠키 전송 (HTTPS 필수)

### XSS 방어

* **Content Security Policy (CSP)** — 실행 가능한 스크립트 소스 제한
* **HttpOnly Cookie** — JavaScript에서 접근 불가
* **입력 이스케이핑** — 사용자 입력을 HTML로 렌더링할 때

```typescript
// HTML escape 유틸리티 (framework-agnostic)
function escapeHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}
```

> **Fastify 구현**(`@fastify/cors`, `@fastify/helmet` CSP 설정)은 [fastify/security.md](fastify/security.md#fastifycors)에 정식 정의가 있다.

## 6. Secrets 관리

### 환경 변수 검증

```typescript
import { z } from 'zod';

const envSchema = z.object({
  NODE_ENV: z.enum(['development', 'production', 'test']).default('development'),
  PORT: z.coerce.number().default(3000),
  DATABASE_URL: z.url(),
  JWT_ACCESS_SECRET: z.string().min(32),
  JWT_REFRESH_SECRET: z.string().min(32),
  REDIS_URL: z.url().optional(),
}).refine((e) => e.JWT_ACCESS_SECRET !== e.JWT_REFRESH_SECRET, {
  error: 'JWT_ACCESS_SECRET and JWT_REFRESH_SECRET must differ',
});

// 앱 시작 시 검증 — 실패하면 즉시 종료
export const env = envSchema.parse(process.env);
```

### .env 관리

```bash
# .gitignore — .env.production까지 모두 막고 예시 파일만 허용
.env*
!.env.example

# .env.example (커밋 — 변수명만, 값은 비움)
DATABASE_URL=
JWT_ACCESS_SECRET=
JWT_REFRESH_SECRET=
REDIS_URL=
```

### 비밀 저장과 회전

* **저장** — 프로덕션 값은 secret manager나 배포 플랫폼의 secret에 둔다. 저장소, Docker 이미지 레이어, 로그, 오류 메시지에 남기지 않는다
* **범위** — 환경(dev/prod)과 용도마다 다른 값을 쓰고 최소 권한을 준다. 하나가 새도 나머지는 안전하다
* **회전** — 두 값을 잠시 함께 받을 수 있게 만들어 중단 없이 바꾼다
* **유출 대응** — 커밋됐다면 기록에서 지우는 것보다 **폐기와 재발급이 먼저**다. 이미 복제됐다고 본다. 그다음 접근 로그로 피해를 확인한다

## 7. SSRF 방어

사용자가 준 URL(웹훅 주소, 이미지 가져오기, 미리보기)을 서버가 요청하면 내부망과 클라우드 메타데이터(`169.254.169.254`)에 접근하는 통로가 된다. 대상이 정해져 있으면 **호스트 허용 목록**을 쓴다. 임의의 URL을 받아야 하면 **연결하는 IP**를 검사한다.

```typescript
// lib/safe-fetch.ts
import { lookup } from 'node:dns';
import { isIP } from 'node:net';
import ipaddr from 'ipaddr.js';
import { Agent, fetch } from 'undici';
import { BadRequestError } from '../errors/http.js';

// 공인 주소만 통과. loopback·사설·링크 로컬·IPv4-mapped IPv6를 모두 거른다
const isPublicIp = (ip: string) => ipaddr.process(ip).range() === 'unicast';

const publicOnlyAgent = new Agent({
  connect: {
    // 여기서 돌려준 IP로 그대로 연결한다. 미리 조회해 검사하고 fetch가 다시 조회하게 두면
    // 그 사이 DNS 응답을 내부 IP로 바꾸는 공격(DNS rebinding)에 뚫린다
    lookup(hostname, options, callback) {
      lookup(hostname, { ...options, all: true }, (err, addresses) => {
        const [first] = addresses ?? [];
        if (err || !first) return callback(err ?? new Error('No address'), '', 0);
        if (!addresses.every(({ address }) => isPublicIp(address))) {
          return callback(new Error('Blocked address'), '', 0);
        }
        if (options.all) return callback(null, addresses);
        callback(null, first.address, first.family);
      });
    },
  },
});

export async function fetchUserUrl(input: string) {
  const url = new URL(input);
  const host = url.hostname.replace(/^\[|\]$/g, ''); // [::1] → ::1

  // IP를 직접 적은 URL은 lookup을 거치지 않으므로 따로 검사한다
  if (url.protocol !== 'https:' || (isIP(host) && !isPublicIp(host))) {
    throw new BadRequestError('URL is not allowed.');
  }

  return fetch(url, {
    dispatcher: publicOnlyAgent,
    redirect: 'error', // 공개 URL이 내부 주소로 리다이렉트할 수 있다
    signal: AbortSignal.timeout(5_000),
  });
}
```

응답 본문은 크기를 제한해 읽고, 내용이나 상세 오류를 사용자에게 그대로 돌려주지 않는다. 네트워크에서도 앱의 나가는 연결을 제한하고 AWS는 IMDSv2를 강제한다.

## 8. 웹훅 서명 검증

웹훅 URL은 누구나 호출할 수 있으므로 서명으로 발신자를 확인한다. 제공자의 SDK(예: Stripe `webhooks.constructEvent`)가 있으면 그것을 쓴다.

```typescript
import { createHmac, timingSafeEqual } from 'node:crypto';

export function verifyWebhookSignature(input: {
  rawBody: Buffer; // JSON.parse 전의 바이트. 다시 stringify하면 서명이 달라진다
  timestamp: string;
  signature: string; // hex
  secret: string;
}): boolean {
  // 가로챈 요청의 재전송을 막는다 (숫자가 아니면 NaN → 거부)
  const age = Math.abs(Date.now() / 1000 - Number(input.timestamp));
  if (!(age <= 300)) return false;

  const expected = createHmac('sha256', input.secret)
    .update(`${input.timestamp}.`)
    .update(input.rawBody)
    .digest();
  const actual = Buffer.from(input.signature, 'hex');

  // ===는 걸린 시간으로 서명을 추측하게 한다
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}
```

* **raw body** — Fastify는 웹훅 plugin 안에서만 `addContentTypeParser('application/json', { parseAs: 'buffer' }, (_req, body, done) => done(null, body))`, NestJS는 `NestFactory.create(AppModule, { rawBody: true })`
* **중복 수신** — 제공자는 같은 이벤트를 다시 보낸다. 이벤트 ID를 unique 컬럼에 저장해 한 번만 처리한다
* **빠른 응답** — 검증하고 저장한 뒤 바로 2xx를 돌려주고 처리는 큐에서 한다. 오래 걸리면 제공자가 실패로 보고 재전송한다

## 9. 파일 업로드

* **크기** — 파일 크기·개수 상한을 parser에서 건다. 다 받은 뒤 검사하면 메모리가 먼저 찬다
* **실제 타입** — 확장자와 `Content-Type`은 클라이언트가 정한 값이므로 앞부분 바이트로 판별한다. SVG·HTML은 스크립트를 실행할 수 있어 제외한다
* **이름** — 저장 이름은 서버가 만든다. 원래 이름을 경로에 쓰면 `../`로 다른 파일을 덮어쓸 수 있다
* **위치** — 앱 서버의 디스크가 아니라 비공개 object storage에 두고, 소유권을 확인한 뒤 짧은 만료의 signed URL로 내려준다. 앱과 다른 도메인에서 `X-Content-Type-Options: nosniff`로 제공한다

```typescript
import { randomUUID } from 'node:crypto';
import { fileTypeFromBuffer } from 'file-type';
import { BadRequestError } from '../errors/http.js';

const EXTENSIONS: Record<string, string> = { 'image/png': 'png', 'image/jpeg': 'jpg', 'application/pdf': 'pdf' };

export async function toStoredObject(content: Buffer, userId: number) {
  const detected = await fileTypeFromBuffer(content);
  const extension = detected && EXTENSIONS[detected.mime];
  if (!detected || !extension) throw new BadRequestError('Unsupported file type.');

  return { key: `uploads/${userId}/${randomUUID()}.${extension}`, contentType: detected.mime, body: content };
}
```

## 10. 의존성 공급망

* **lockfile 고정** — CI는 `pnpm install --frozen-lockfile`. lockfile 없이 설치하면 검토하지 않은 버전이 들어온다
* **설치 스크립트 차단** — 악성 패키지는 대개 `postinstall`에서 실행된다. pnpm은 `allowBuilds`에 적은 패키지만 실행한다. npm은 `--ignore-scripts`
* **갓 나온 버전 미루기** — 탈취된 버전은 보통 며칠 안에 내려간다. pnpm `minimumReleaseAge`를 유지하거나 늘린다
* **취약점 점검** — CI에서 `pnpm audit --prod`를 돌리고 업데이트 PR을 자동으로 받는다
* **GitHub Actions** — 외부 action은 tag가 아니라 commit SHA로 고정하고(`uses: owner/action@<40자리 SHA>`), workflow의 `permissions`를 `contents: read`부터 시작한다. tag는 다른 코드로 옮겨질 수 있다

## 11. 핵심 원칙 요약

1. **Access Token은 짧게, Refresh Token은 httpOnly cookie** — 한 번만 쓰고, 10초가 지나 재사용되면 family 전체 폐기
2. **Argon2id로 패스워드 해싱** — bcrypt보다 안전 (메모리 하드)
3. **Input validation은 2단계** — Schema(구조) + Zod(비즈니스)
4. **Rate limiting은 엔드포인트별** — 로그인은 더 엄격하게
5. **CORS는 whitelist** — `origin: '*'` 절대 금지
6. **환경 변수는 시작 시 검증** — 런타임 에러 방지
7. **소유권은 쿼리 조건으로** — ID를 바꿔 남의 데이터를 볼 수 없게
8. **밖에서 온 URL·웹훅·파일은 믿지 않는다** — 연결 IP, 서명, 실제 타입을 확인

---

## Related

- [fastify/security.md](fastify/security.md) — `@fastify/jwt`, `@fastify/rate-limit`, `@fastify/cors`, `@fastify/helmet` 구현
- [nestjs/security.md](nestjs/security.md) — 전역 guard, 토큰 회전, throttler 구현
- [api-design.md](api-design.md) — 입력 검증·스키마 기반 방어
- [networking.md](networking.md) — TLS·CORS·보안 헤더
- [deployment.md](deployment.md) — 시크릿 관리·환경 변수
- [system-design.md](system-design.md) — 인프라 레벨 Rate Limiting·WAF
