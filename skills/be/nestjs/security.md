# NestJS Security

> 이 파일은 **NestJS** 전용 구현을 다룬다. NestJS 11에서 다른 점은 해당 위치에 표시한다(가드·토큰·로그인 제한 코드는 11에서도 그대로 동작한다).
> Framework-agnostic 보안 이론(JWT 구조, RBAC와 ABAC, 비밀번호 해싱, CSRF·XSS, rate limit 전략)은 [../security.md](../security.md)를 참조하라.

## 목차

1. [요청이 지나는 검사](#요청이-지나는-검사)
2. [`user` 모양과 데코레이터](#user-모양과-데코레이터)
3. [토큰 발급과 검증](#토큰-발급과-검증)
4. [전역 `JwtAuthGuard`와 `RolesGuard`](#전역-jwtauthguard와-rolesguard)
5. [Refresh 회전과 로그아웃](#refresh-회전과-로그아웃)
6. [소유권을 조건에 넣는 조회](#소유권을-조건에-넣는-조회)
7. [로그인 제한](#로그인-제한)
8. [보안 헤더, CORS, CSRF](#보안-헤더-cors-csrf)
9. [확인할 요청](#확인할-요청)
10. [Related](#related)

## 요청이 지나는 검사

새 라우트는 아무 표시가 없으면 로그인이 필요하다. 공개가 예외여야 데코레이터를 빠뜨렸을 때 막히는 쪽으로 틀린다.

| 순서 | 검사 | 실패 |
|---|---|---|
| 1 | `ThrottlerGuard`: 요청 수. 인증보다 앞이라 토큰을 추측하는 요청도 센다 | 429 |
| 2 | `JwtAuthGuard`: access token을 검증해 `request.user`에 `{ id, role }`을 넣는다. `@Public()`이면 통과 | 401 |
| 3 | `RolesGuard`: `@Roles()`가 있으면 역할을 비교한다 | 403 |
| 4 | Repository 조건: 이 사용자의 리소스인가 | 404 |

패키지는 `@nestjs/jwt`, `@nestjs/throttler`, `@node-rs/argon2`, `cookie-parser`를 쓴다. 아래 예시는 `@nestjs/*`, `drizzle-orm`, `node:crypto`의 import를 생략했다.

> 공식 패키지 [`@nestjs/authentication`](https://docs.nestjs.com/security/authentication)과 [`@nestjs/authorization`](https://docs.nestjs.com/security/authorization)도 있다(NestJS 11에서는 쓸 수 없다). 세션, refresh 회전, 2단계 인증, OIDC까지 필요한 새 프로젝트라면 먼저 검토한다. 이 문서는 NestJS 11에서도 쓸 수 있는 `@nestjs/jwt` 구성을 다룬다.

## `user` 모양과 데코레이터

JWT payload를 그대로 `request.user`에 넣지 않는다. 표준 claim은 `sub`라 `user.id`가 `undefined`가 되고, 그 값이 소유권 조건에 들어간다.

```typescript
// src/common/auth/auth-user.ts
export const ROLE_LEVEL = { user: 1, admin: 2, super_admin: 3 } as const;
export type Role = keyof typeof ROLE_LEVEL;
export const isRole = (value: unknown): value is Role =>
  typeof value === 'string' && Object.hasOwn(ROLE_LEVEL, value);
export interface AuthUser { readonly id: string; readonly role: Role }
export interface AuthRequest { readonly headers: { readonly authorization?: string }; user?: AuthUser }

export const IS_PUBLIC_KEY = 'auth:isPublic';
export const Public = () => SetMetadata(IS_PUBLIC_KEY, true);
export const ROLES_KEY = 'auth:roles';
export const Roles = (...roles: [Role, ...Role[]]) => SetMetadata(ROLES_KEY, roles);

export const CurrentUser = createParamDecorator(
  (field: keyof AuthUser | undefined, context: ExecutionContext): AuthUser | string => {
    const { user } = context.switchToHttp().getRequest<AuthRequest>();
    if (!user) throw new UnauthorizedException(); // undefined를 넘기면 조건이 빠진 쿼리가 될 수 있다
    return field ? user[field] : user;
  },
);
```

## 토큰 발급과 검증

access와 refresh는 키를 나눈다. 같은 키를 쓰면 7일짜리 refresh를 `Authorization` 헤더에 넣어 access처럼 쓸 수 있다. 검증할 때는 `algorithms`를 고정한다.

```typescript
// src/common/auth/token.service.ts
import { isRole, type AuthUser } from './auth-user';

export const AUTH_OPTIONS = Symbol('AUTH_OPTIONS');
export interface AuthOptions { accessSecret: string; refreshSecret: string; issuer: string; audience: string }
export interface RefreshClaims { readonly jti: string; readonly familyId: string }
const ACCESS_TTL_MS = 15 * 60 * 1000;

@Injectable()
export class TokenService {
  constructor(private readonly jwt: JwtService, @Inject(AUTH_OPTIONS) private readonly options: AuthOptions) {}

  signAccess({ id, role }: AuthUser): Promise<string> {
    return this.sign({ sub: id, role }, this.options.accessSecret, new Date(Date.now() + ACCESS_TTL_MS));
  }
  signRefresh({ jti, familyId }: RefreshClaims, expiresAt: Date): Promise<string> {
    return this.sign({ jti, familyId }, this.options.refreshSecret, expiresAt);
  }

  async verifyAccess(token: string): Promise<AuthUser> {
    const { sub, role } = await this.verify(token, this.options.accessSecret);
    if (typeof sub !== 'string' || !isRole(role)) throw new UnauthorizedException();
    return { id: sub, role };
  }
  async verifyRefresh(token: string): Promise<RefreshClaims> {
    const { jti, familyId } = await this.verify(token, this.options.refreshSecret);
    if (typeof jti !== 'string' || typeof familyId !== 'string') throw new UnauthorizedException();
    return { jti, familyId };
  }

  private sign(claims: object, secret: string, expiresAt: Date): Promise<string> {
    const { issuer, audience } = this.options;
    const exp = Math.floor(expiresAt.getTime() / 1000);
    return this.jwt.signAsync({ ...claims, exp }, { secret, issuer, audience, algorithm: 'HS256' });
  }

  private async verify(token: string, secret: string): Promise<Record<string, unknown>> {
    const { issuer, audience } = this.options;
    try {
      const claims = await this.jwt.verifyAsync<Record<string, unknown>>(token, {
        secret, issuer, audience, algorithms: ['HS256'],
      });
      // jsonwebtoken은 exp가 없으면 만료 검사를 건너뛴다
      if (typeof claims.exp !== 'number') throw new Error('exp is required');
      return claims;
    } catch {
      throw new UnauthorizedException();
    }
  }
}
```

`AuthModule`은 `JwtModule.register({})`를 import하고, `AUTH_OPTIONS`를 `useFactory`로 `ConfigService`에서 만들고, `TokenService`를 export한다. 두 키는 서로 다른 32바이트 이상의 값이고, 시작할 때 검증한다([../security.md](../security.md#6-secrets-관리)).

## 전역 `JwtAuthGuard`와 `RolesGuard`

```typescript
// src/common/guards/jwt-auth.guard.ts
import { IS_PUBLIC_KEY, ROLE_LEVEL, ROLES_KEY, type AuthRequest, type Role } from '../auth/auth-user';
import { TokenService } from '../auth/token.service';

@Injectable()
export class JwtAuthGuard implements CanActivate {
  constructor(private readonly reflector: Reflector, private readonly tokens: TokenService) {}

  async canActivate(context: ExecutionContext): Promise<boolean> {
    const targets = [context.getHandler(), context.getClass()];
    if (this.reflector.getAllAndOverride<boolean | undefined>(IS_PUBLIC_KEY, targets)) return true;
    const request = context.switchToHttp().getRequest<AuthRequest>();
    const token = /^Bearer (\S+)$/i.exec(request.headers.authorization ?? '')?.[1];
    if (!token) throw new UnauthorizedException();
    request.user = await this.tokens.verifyAccess(token);
    return true;
  }
}

// src/common/guards/roles.guard.ts
@Injectable()
export class RolesGuard implements CanActivate {
  constructor(private readonly reflector: Reflector) {}

  canActivate(context: ExecutionContext): boolean {
    const targets = [context.getHandler(), context.getClass()];
    const required = this.reflector.getAllAndOverride<Role[] | undefined>(ROLES_KEY, targets);
    if (!required) return true;
    const { user } = context.switchToHttp().getRequest<AuthRequest>();
    if (!user) throw new UnauthorizedException(); // @Public()과 @Roles()를 함께 붙인 실수
    return required.some((role) => ROLE_LEVEL[user.role] >= ROLE_LEVEL[role]); // false면 403
  }
}

// src/app.module.ts — APP_GUARD는 등록한 순서대로 실행된다. 여러 모듈에 흩어 두면 모듈 순서를 따르므로 한 배열에 모은다
@Module({
  imports: [AuthModule, ThrottlerModule.forRoot(THROTTLERS)], // THROTTLERS는 「로그인 제한」
  providers: [
    { provide: APP_GUARD, useClass: ThrottlerGuard },
    { provide: APP_GUARD, useClass: JwtAuthGuard },
    { provide: APP_GUARD, useClass: RolesGuard },
  ],
})
export class AppModule {}
```

- 라우트마다 `@UseGuards(JwtAuthGuard)`를 붙이는 방식은 빠뜨린 라우트를 조용히 공개한다. 전역으로 등록하고 예외에만 `@Public()`을 붙인다.
- `@Public()`은 핸들러에만 붙인다. 클래스에 붙이면 나중에 추가한 핸들러까지 공개된다.
- `getAllAndOverride`는 핸들러에 값이 있으면 그것만 쓴다. `@Roles('admin')` 클래스 안의 핸들러에 `@Roles('user')`를 붙이면 그 핸들러는 느슨해진다.
- Swagger 경로에서는 가드가 실행되지 않는다([./swagger.md](./swagger.md#접근-경로)).
- 전역 가드는 WebSocket gateway에도 걸리는데 위 코드는 HTTP 요청만 읽는다. gateway에는 연결 시점의 인증을 따로 둔다.

## Refresh 회전과 로그아웃

로그인 한 번이 행 하나(family)다. 유효한 refresh는 `current_jti`와 일치하는 것 하나이고, 직전 토큰은 회전 뒤 10초 동안만 받아 준다([이유](../security.md#세션-폐기)).

```typescript
// src/core/database/schema/auth-sessions.ts
export type AuthSession = typeof authSessions.$inferSelect;
export const authSessions = pgTable('auth_sessions', {
  familyId: uuid('family_id').primaryKey(),
  userId: uuid('user_id').notNull().references(() => users.id, { onDelete: 'cascade' }),
  currentJti: uuid('current_jti').notNull(),
  previousJti: uuid('previous_jti'), // 첫 회전 전에는 null
  rotatedAt: timestamp('rotated_at', { withTimezone: true }),
  expiresAt: timestamp('expires_at', { withTimezone: true }).notNull(), // 회전해도 늘리지 않는다(절대 만료)
  revokedAt: timestamp('revoked_at', { withTimezone: true }),
}, (t) => [index('auth_sessions_user_id_idx').on(t.userId)]);

// src/modules/auth/auth-sessions.repository.ts — create(userId, expiresAt)는 생략: 두 ID를 randomUUID()로 insert
async rotate({ familyId, jti }: RefreshClaims): Promise<AuthSession | undefined> {
  const { currentJti, previousJti, rotatedAt, revokedAt, expiresAt } = authSessions;
  const isAlive = and(eq(authSessions.familyId, familyId), isNull(revokedAt), gt(expiresAt, sql`now()`));
  const [rotated] = await this.db.update(authSessions)
    .set({ currentJti: randomUUID(), previousJti: jti, rotatedAt: sql`now()` })
    .where(and(isAlive, eq(currentJti, jti))).returning();
  if (rotated) return rotated;
  // 방금 회전된 직전 토큰 = 함께 보낸 탭이나 응답을 놓친 재시도. 회전하지 않고 현재 토큰을 다시 준다
  const isRecent = gt(rotatedAt, sql`now() - interval '10 seconds'`);
  const [current] = await this.db.select().from(authSessions).where(and(isAlive, eq(previousJti, jti), isRecent));
  return current;
}

async revokeFamily(familyId: string): Promise<void> {
  await this.db.update(authSessions).set({ revokedAt: sql`now()` })
    .where(and(eq(authSessions.familyId, familyId), isNull(authSessions.revokedAt)));
}
```

확인과 교체를 `UPDATE` 한 문장으로 한다. `SELECT` 뒤에 `UPDATE`하면 같은 토큰을 동시에 보낸 두 요청이 모두 통과한다.

```typescript
// src/modules/auth/auth.service.ts — 생성자(users, sessions, tokens)와 logger는 생략. SESSION_TTL_MS는 7일
// hashPassword·verifyPassword는 ../security.md의 Argon2id 함수, users는 삭제된 사용자를 반환하지 않는다
private readonly dummyHash = hashPassword(randomUUID());
async login(email: string, password: string) {
  const user = await this.users.findByEmail(email);
  // 없는 이메일도 같은 시간을 써야 응답 시간으로 가입 여부를 알아낼 수 없다
  const matches = await verifyPassword(user?.passwordHash ?? (await this.dummyHash), password);
  if (!user || !matches) throw new UnauthorizedException('Invalid email or password');
  return this.issue(user, await this.sessions.create(user.id, new Date(Date.now() + SESSION_TTL_MS)));
}

async refresh(refreshToken: string) {
  const claims = await this.tokens.verifyRefresh(refreshToken);
  const session = await this.sessions.rotate(claims);
  if (!session) {
    // 서명은 맞는데 현재 토큰도 방금 회전된 토큰도 아니다 = 이미 쓴 토큰. 누가 훔쳤는지 알 수 없으니 family를 끊는다
    await this.sessions.revokeFamily(claims.familyId);
    this.logger.warn(`Refresh token reused or session revoked: family=${claims.familyId}`);
    throw new UnauthorizedException();
  }
  const user = await this.users.findById(session.userId); // 바뀐 역할과 삭제를 여기서 반영한다
  if (!user) throw new UnauthorizedException();
  return this.issue(user, session);
}

async logout(refreshToken: string): Promise<void> {
  const claims = await this.tokens.verifyRefresh(refreshToken).catch(() => null);
  if (claims) await this.sessions.revokeFamily(claims.familyId);
}

private async issue(user: AuthUser, { familyId, currentJti: jti, expiresAt }: AuthSession) {
  const accessToken = await this.tokens.signAccess(user);
  const refreshToken = await this.tokens.signRefresh({ jti, familyId }, expiresAt);
  return { accessToken, refreshToken, expiresAt };
}

// src/modules/auth/auth.controller.ts — path는 글로벌 prefix와 버전까지 포함한 실제 경로로 쓴다
const COOKIE = 'refreshToken';
const COOKIE_OPTIONS: CookieOptions = { httpOnly: true, secure: true, sameSite: 'strict', path: '/auth' };

@Public() @Post('login') @HttpCode(200)
@Throttle({ default: { limit: 30, ttl: minutes(15) }, account: { limit: 5, ttl: minutes(15) } })
async login(@Body() dto: LoginDto, @Req() req: Request, @Res({ passthrough: true }) res: Response) {
  const issued = await this.auth.login(dto.email, dto.password);
  const previous: unknown = req.cookies?.[COOKIE]; // 새 쿠키가 덮어쓸 세션. 남겨 두면 만료까지 유효하다
  if (typeof previous === 'string') await this.auth.logout(previous);
  return this.respond(res, issued);
}

@Public() @Post('refresh') @HttpCode(200) // access가 만료된 뒤에 부르므로 refresh 쿠키로만 확인한다
async refresh(@Req() req: Request, @Res({ passthrough: true }) res: Response) {
  const token: unknown = req.cookies?.[COOKIE];
  if (typeof token !== 'string') throw new UnauthorizedException();
  return this.respond(res, await this.auth.refresh(token));
}

@Public() @Post('logout') @HttpCode(204)
async logout(@Req() req: Request, @Res({ passthrough: true }) res: Response): Promise<void> {
  const token: unknown = req.cookies?.[COOKIE];
  if (typeof token === 'string') await this.auth.logout(token);
  res.clearCookie(COOKIE, COOKIE_OPTIONS); // path가 다르면 브라우저가 지우지 않는다
}

private respond(res: Response, issued: { accessToken: string; refreshToken: string; expiresAt: Date }) {
  res.cookie(COOKIE, issued.refreshToken, { ...COOKIE_OPTIONS, expires: issued.expiresAt });
  return { accessToken: issued.accessToken };
}
```

- `LoginDto`는 이메일을 trim·소문자로 바꾸고 비밀번호는 `@MaxLength(128)`만 본다. 가입 규칙을 로그인에 걸면 규칙을 바꾼 뒤 기존 사용자가 못 들어온다.
- `revokeFamily`를 예외를 던지는 트랜잭션 안에 넣지 않는다. 폐기까지 롤백된다.
- 탭 여러 개가 같은 토큰으로 동시에 refresh해도 회전은 한 번이고 모두 같은 새 토큰을 받는다. 10초가 지나 다시 오면 재사용으로 잡혀 로그아웃된다.
- 로그아웃하거나 역할을 바꿔도 이미 나간 access는 최대 15분 유효하다. 즉시 막아야 하면 `JwtAuthGuard`에서 세션을 조회한다. 비밀번호를 바꾸면 그 사용자의 모든 family를 폐기한다.

## 소유권을 조건에 넣는 조회

```typescript
// src/modules/orders/orders.repository.ts
async findOwned(id: string, userId: string): Promise<Order> {
  const [order] = await this.db.select().from(orders).where(and(eq(orders.id, id), eq(orders.userId, userId)));
  if (!order) throw new NotFoundException(); // 403이면 그 ID가 있다는 사실을 알려 준다
  return order;
}
```

조회한 뒤 `if (order.userId !== user.id)`로 비교하면 한 곳만 빠뜨려도 뚫린다. 컨트롤러는 `@CurrentUser('id') userId: string`을 서비스에 넘긴다([./controllers.md](./controllers.md#전체-crud-예시)). 수정·삭제도 같은 조건을 `UPDATE`·`DELETE`의 `where`에 넣고 0행이면 404를 낸다. `userId`는 body·query·일반 헤더에서 받지 않는다. 관리자 조회는 이 조건을 느슨하게 하지 말고 `@Roles('admin')` 라우트를 따로 둔다.

## 로그인 제한

IP만 세면 같은 회사·통신사 사용자가 함께 막히고, 이메일만 세면 남의 계정을 일부러 잠글 수 있다. IP당, 이메일+IP당 제한을 함께 걸고 이메일당 제한은 크게 둔다.

```typescript
// src/common/auth/throttlers.ts
function accountEmail(req: { body?: { email?: unknown } }): string {
  const email = req.body?.email; // 가드는 ValidationPipe보다 먼저 실행되므로 타입을 직접 확인한다
  return typeof email === 'string' ? email.trim().toLowerCase() : '';
}
const hasNoEmail = (context: ExecutionContext) => !accountEmail(context.switchToHttp().getRequest());
export const THROTTLERS: ThrottlerOptions[] = [
  { name: 'default', ttl: minutes(1), limit: 100 }, // IP당. 라우트마다 따로 센다
  {
    name: 'account', ttl: minutes(15), limit: 5, // body에 email이 있는 라우트만, 이메일+IP당
    skipIf: hasNoEmail,
    getTracker: (req) => `${accountEmail(req)}|${normalizeIp(req.ip)}`, // normalizeIp는 '@nestjs/throttler'가 제공한다
  },
  // 이메일당. 여러 IP로 나눈 추측을 막는다. ttl이 짧은 것부터 검사하므로 위에서 막힌 요청은 여기서 세지 않는다
  { name: 'accountTotal', ttl: hours(1), limit: 100, skipIf: hasNoEmail, getTracker: accountEmail },
];
```

- **프록시 뒤 IP**: 프록시의 주소를 지정한다. Express는 `app.set('trust proxy', ['loopback', '10.0.0.0/8'])`, Fastify는 `new FastifyAdapter({ trustProxy: '10.0.0.0/8' })`. 설정이 없으면 모든 사용자가 프록시 IP 하나로 묶인다. `true`로 두면 클라이언트가 보낸 `X-Forwarded-For`를 믿어 헤더만 바꾸면 제한을 피한다. Fastify에는 숫자(hop 수)를 주지 않는다. 아무 프록시도 믿지 않는 설정이 된다.
- **인스턴스가 둘 이상**: 기본 저장소는 프로세스 메모리라 인스턴스마다 따로 센다. `storage`에 Redis 구현을 넣는다. 커뮤니티 패키지 `@nest-lab/throttler-storage-redis`는 `peerDependencies`가 지금 쓰는 NestJS를 포함할 때만 쓰고, 아니면 `ThrottlerStorage`를 구현한다.
- **`accountTotal`을 낮추지 않는다**: 1시간 100회면 IP 하나(시간당 20회)로는 채울 수 없고, 채워져도 1시간 안에 풀린다. 낮추거나 창을 늘리면 남의 계정을 잠그기 쉬워진다. 한도를 넘으면 알리고 CAPTCHA나 이메일 확인 같은 추가 검증을 요구한다.
- 헬스체크에는 `@Public()`과 `@SkipThrottle({ default: true, account: true })`을 함께 붙인다.

## 보안 헤더, CORS, CSRF

```typescript
// src/main.ts
const ALLOWED_ORIGINS = ['https://app.example.com'];
const app = await NestFactory.create<NestExpressApplication>(AppModule);
app.useSecurityHeaders(); // 내장(기본값은 Helmet과 같다). NestJS 11은 helmet을 설치해 app.use(helmet())
app.enableCors({
  origin: ALLOWED_ORIGINS, // 생략하거나 true로 두면 모든 사이트가 허용된다. true + credentials는 로그인된 응답까지 내준다
  credentials: true, allowedHeaders: ['Content-Type', 'Authorization'],
  methods: ['GET', 'POST', 'PATCH', 'DELETE'], // Fastify 기본값에는 PATCH·DELETE가 없다
});
app.enableCsrfProtection({ trustedOrigins: ALLOWED_ORIGINS }); // 내장. NestJS 11에는 없다
app.set('trust proxy', ['loopback', '10.0.0.0/8']);
app.use(cookieParser()); // Fastify adapter는 @fastify/cookie와 reply.setCookie
```

- 앞의 세 줄은 `create()` 바로 뒤에 부른다. 먼저 등록된 미들웨어가 직접 응답하면 적용되지 않는다. CORS를 CSRF보다 먼저 불러야 CSRF의 403에도 CORS 헤더가 붙는다.
- `SameSite=Strict` 쿠키는 `app.example.com`에서 `api.example.com`으로는 전송된다. 등록 도메인이 다르면 전송되지 않으므로 `SameSite=None`으로 바꾸고 CSRF 방어를 반드시 켠다(NestJS 11은 `csrf-csrf` 같은 토큰 방식).

## 확인할 요청

E2E 테스트로 고정한다([./testing.md](./testing.md)). 이 테스트에서는 가드를 override하지 않고 실제 토큰으로 요청한다. 가드를 바꿔치기하면 아래 결함이 하나도 드러나지 않는다.

| 요청 | 기대 |
|---|---|
| 토큰 없음, 만료, 다른 키·알고리즘·audience로 서명, refresh를 `Authorization`에 넣음 | 401 |
| `@Public()` 라우트를 토큰 없이 | 200 |
| `@Roles('admin')` 라우트를 `user`로 / `super_admin`으로 | 403 / 200 |
| 남의 리소스 조회·수정·삭제 | 404 |
| 두 번 회전한 refresh나 10초가 지난 직전 refresh(`rotated_at`을 과거로 옮긴다), 그 뒤 같은 family의 최신 refresh, 로그아웃한 refresh | 모두 401 |
| 같은 refresh를 동시에 여러 번 | 모두 200, 새 `jti`는 하나. 그 토큰으로 다시 refresh해도 200 |
| 이전 쿠키를 가진 채 로그인한 뒤 이전 refresh / 다른 기기의 refresh | 401 / 200 |
| 같은 이메일·IP로 로그인 6번째(비밀번호가 맞거나 `X-Forwarded-For` 앞에 값을 덧붙여도) | 429 |

## Related

- [../security.md](../security.md): 인증·인가 이론, 비밀번호 해싱, 비밀 관리 · [../fastify/security.md](../fastify/security.md): Fastify 구현
- [./request-lifecycle.md](./request-lifecycle.md): 가드 실행 순서 · [./validation.md](./validation.md): whitelist로 mass assignment 막기 · [./observability.md](./observability.md#민감정보-redact): `authorization`·`cookie` redact
- 공식 문서: [Guards](https://docs.nestjs.com/guards), [Rate limiting](https://docs.nestjs.com/security/rate-limiting), [Security headers](https://docs.nestjs.com/security/helmet), [CORS](https://docs.nestjs.com/security/cors), [CSRF](https://docs.nestjs.com/security/csrf)
