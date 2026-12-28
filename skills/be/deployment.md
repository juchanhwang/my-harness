# Deployment

## 목차

1. [Zero-Downtime Deployment 전략](#zero-downtime-deployment-전략)
2. [Feature Flags](#feature-flags)
3. [Backward Compatible Schema Migration](#backward-compatible-schema-migration)
4. [Rollback 전략](#rollback-전략)
5. [Docker Multi-Stage Build](#docker-multi-stage-build)
6. [Railway / Vercel 배포 패턴](#railway--vercel-배포-패턴)
7. [실무 체크리스트](#실무-체크리스트)

## Zero-Downtime Deployment 전략

### Blue-Green Deployment

두 개의 동일한 환경(Blue, Green)을 유지. 하나에 배포 후 트래픽을 전환.

```
Before:  LB ──→ Blue (v1.0) ← active
               Green (idle)

Deploy:  LB ──→ Blue (v1.0) ← active
               Green (v1.1) ← deploying & testing

Switch:  LB ──→ Green (v1.1) ← active
               Blue (v1.0) ← standby (rollback ready)
```

**장점**: 즉시 rollback 가능 (LB 전환만 하면 됨)
**단점**: 인프라 비용 2배

### Canary Deployment

새 버전에 소량의 트래픽만 보내서 검증 후 점진적 확대.

```
Phase 1: 5% → new version, 95% → old version
Phase 2: 25% → new version, 75% → old version
Phase 3: 50% → new version, 50% → old version
Phase 4: 100% → new version
```

### Rolling Deployment

인스턴스를 하나씩 순차적으로 교체.

```
[v1] [v1] [v1] [v1]
[v2] [v1] [v1] [v1]  ← 첫 번째 교체
[v2] [v2] [v1] [v1]
[v2] [v2] [v2] [v1]
[v2] [v2] [v2] [v2]  ← 완료
```

## Feature Flags

배포와 릴리즈를 분리. 코드는 배포하되, 기능은 flag로 제어.

```typescript
import { createHash } from 'node:crypto';

// 간단한 Feature Flag 구현
interface FeatureFlag {
  name: string;
  enabled: boolean;
  rolloutPercentage?: number; // 0-100
  allowedUserIds?: string[];
}

class FeatureFlagService {
  private flags = new Map<string, FeatureFlag>(); // DB·Redis에서 주기적으로 채운다 (생략)

  async isEnabled(flagName: string, userId?: string): Promise<boolean> {
    const flag = this.flags.get(flagName);
    if (!flag?.enabled) return false;

    // 특정 사용자 허용
    if (userId && flag.allowedUserIds?.includes(userId)) return true;

    // 비율이 없으면: 허용 목록이 있을 때는 목록만, 없을 때는 전체 공개
    const percentage = flag.rolloutPercentage ?? (flag.allowedUserIds ? 0 : 100);
    if (percentage >= 100) return true;
    if (!userId) return false; // 사용자를 모르면 버킷을 정할 수 없다. true를 주면 익명 요청에 100% 열린다

    // 점진적 롤아웃
    return this.bucket(flagName, userId) < percentage;
  }

  // flag 이름을 섞어야 flag마다 다른 사용자 집합이 뽑힌다
  private bucket(flagName: string, userId: string): number {
    return createHash('sha256').update(`${flagName}:${userId}`).digest().readUInt32BE(0) % 100;
  }
}

// 사용
app.get('/api/dashboard', { preHandler: [app.authenticate] }, async (request, reply) => {
  const userId = request.user.sub;
  const useNewDashboard = await featureFlags.isEnabled('new-dashboard', userId);

  if (useNewDashboard) {
    return reply.send(await getNewDashboard(userId));
  }
  return reply.send(await getLegacyDashboard(userId));
});
```

### 점진적 롤아웃 전략

```
1. 내부 팀 (allowedUserIds) → 1일 검증
2. 5% 사용자 → 1-2일 모니터링
3. 25% → 에러율, latency 확인
4. 50% → A/B 테스트 결과 비교
5. 100% → 전체 롤아웃
6. Flag 정리 → 코드에서 분기 제거
```

## Backward Compatible Schema Migration

새 코드와 이전 코드가 동시에 실행될 수 있으므로, DB 스키마 변경은 backward compatible해야 한다.

`ALTER TABLE`은 대부분 짧게라도 `ACCESS EXCLUSIVE` 락을 잡는다. 오래 걸리는 쿼리 뒤에서 락을 기다리면 그 뒤의 모든 쿼리도 함께 멈추므로, migration 세션에 `SET lock_timeout = '5s'`를 걸고 실패하면 다시 시도한다.

### 안전한 변경

```sql
-- ✅ 안전: 새 컬럼 추가 (nullable 또는 상수 default)
-- clock_timestamp()·gen_random_uuid() 같은 volatile default는 테이블 전체를 다시 쓴다
ALTER TABLE users ADD COLUMN phone VARCHAR(20) DEFAULT NULL;

-- ✅ 안전: 새 테이블 추가
CREATE TABLE user_preferences (...);

-- ✅ 안전: 새 인덱스 (CONCURRENTLY) — 트랜잭션 밖에서만 실행된다
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_users_email ON users(email);
```

> **Drizzle migrator로는 `CONCURRENTLY`를 실행할 수 없다.** `migrate()`가 밀린 migration 전체를 한 트랜잭션으로 묶어서 `cannot run inside a transaction block` 오류가 난다. 순서는 다음과 같다.
>
> 1. 배포 전에 `psql`이나 별도 스크립트로 `CREATE INDEX CONCURRENTLY`를 실행한다.
> 2. migration 파일(`./drizzle`)에는 `CREATE INDEX IF NOT EXISTS …`를 둔다. 운영에서는 아무 일도 하지 않고, 새 환경에서는 인덱스를 만든다.
> 3. 중간에 실패하면 `INVALID` 인덱스가 남아 쓰기 비용만 낸다. `IF NOT EXISTS`는 이것도 "있음"으로 보므로, `SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid`로 확인하고 `DROP INDEX CONCURRENTLY` 뒤 다시 만든다.

### 위험한 변경 (multi-step 필요)

```sql
-- ❌ 컬럼 이름 변경 → 이전 코드가 깨짐
ALTER TABLE users RENAME COLUMN name TO full_name;

-- ✅ 안전한 컬럼 이름 변경 (각 단계는 따로 배포한다)
-- Step 1: 새 컬럼 추가 (nullable)
ALTER TABLE users ADD COLUMN full_name VARCHAR(255);

-- Step 2: name과 full_name에 함께 쓰는 코드 배포. 읽기는 아직 name
--         이 단계를 빼면 복사한 뒤에 이전 코드가 name에만 쓴 값이 DROP 때 사라진다

-- Step 3: 이전 버전 인스턴스가 모두 내려간 뒤 기존 행 복사. 0행이 될 때까지 반복
--         IS NULL이 아니라 IS DISTINCT FROM: 롤링 배포 중 이전 코드가 name만 바꾼 행도 잡는다
UPDATE users SET full_name = name
WHERE id IN (
  SELECT id FROM users WHERE full_name IS DISTINCT FROM name ORDER BY id LIMIT 1000
);

-- Step 4: 읽기를 full_name으로 바꾼 코드 배포. 쓰기는 계속 양쪽 (여기까지는 바로 롤백 가능)

-- Step 5: name이 NOT NULL이면 먼저 풀고, name 쓰기를 멈춘 코드 배포
ALTER TABLE users ALTER COLUMN name DROP NOT NULL;

-- Step 6: 이전 버전이 모두 내려가고 롤백할 일이 없을 때 삭제
--         full_name에도 NOT NULL이 필요하면 아래 "안전한 NOT NULL 추가"를 따른다
ALTER TABLE users DROP COLUMN name;
```

> 쓰는 곳이 여러 서비스라 Step 2를 한 번에 배포할 수 없으면, `BEFORE INSERT OR UPDATE` 트리거로 두 컬럼을 맞춘다.

```sql
-- ❌ NOT NULL 추가 → 이전 코드가 NULL로 insert해서 실패
--    게다가 테이블 전체를 스캔하는 동안 ACCESS EXCLUSIVE 락으로 읽기까지 막는다
ALTER TABLE users ALTER COLUMN phone SET NOT NULL;

-- ✅ 안전한 NOT NULL 추가 (각 단계는 따로 커밋한다)
-- Step 1: 항상 값을 넣는 코드를 배포하고, 이전 버전이 모두 내려갈 때까지 기다린다

-- Step 2: 기존 NULL 채우기 (업무에 맞는 값으로). 0행이 될 때까지 반복
UPDATE users SET phone = 'unknown'
WHERE id IN (SELECT id FROM users WHERE phone IS NULL ORDER BY id LIMIT 1000);

-- Step 3: NOT VALID라서 기존 행을 스캔하지 않고 새로 쓰는 행만 검사한다
--         Step 2보다 먼저 걸면 phone이 NULL인 기존 행은 다른 컬럼만 고쳐도 실패한다
ALTER TABLE users ADD CONSTRAINT users_phone_not_null CHECK (phone IS NOT NULL) NOT VALID;

-- Step 4: 기존 행 검증. 스캔하지만 읽기·쓰기를 막지 않는다 (SHARE UPDATE EXCLUSIVE)
ALTER TABLE users VALIDATE CONSTRAINT users_phone_not_null;

-- Step 5: 검증된 CHECK가 있으면 SET NOT NULL이 스캔을 건너뛴다. 그 뒤 CHECK는 지운다
ALTER TABLE users ALTER COLUMN phone SET NOT NULL;
ALTER TABLE users DROP CONSTRAINT users_phone_not_null;
```

> - Step 3의 `ADD CONSTRAINT`와 Step 4의 `VALIDATE`가 한 트랜잭션에 있으면 강한 락을 잡은 채로 스캔한다. Drizzle migrator는 밀린 migration을 한 트랜잭션으로 묶으므로, 단계마다 migration을 따로 배포한다.
> - PostgreSQL 18+에서는 CHECK 없이 `ALTER TABLE users ADD CONSTRAINT users_phone_nn NOT NULL phone NOT VALID;` → `VALIDATE CONSTRAINT`로 끝낼 수 있다([ALTER TABLE](https://www.postgresql.org/docs/current/sql-altertable.html)).

## Rollback 전략

### 코드 Rollback

```bash
# 가장 빠름: 이미 빌드된 이전 이미지로 다시 배포 (플랫폼의 rollback 기능도 같은 방식)
kubectl set image deployment/myapp myapp=registry.example.com/myapp:v1.2.3

# 이어서 코드도 되돌린다. merge 커밋이면 git revert -m 1 <commit>
git revert <commit>
git push origin main  # CI/CD가 자동 배포
```

### DB Migration Rollback

Drizzle에는 down migration이 없다. 되돌리는 SQL을 직접 써 두되, migrator는 파일에 있는 SQL을 전부 실행하므로 **반드시 다른 폴더의 별도 파일**에 둔다.

```sql
-- drizzle/0001_add_phone_column.sql (migrator가 실행)
ALTER TABLE users ADD COLUMN phone VARCHAR(20);
```

```sql
-- rollback/0001_add_phone_column.sql (사람이 확인하고 실행)
-- 이미 쌓인 phone 값이 사라진다. 코드만 되돌려도 되면 컬럼은 남겨 둔다
ALTER TABLE users DROP COLUMN phone;
```

## Docker Multi-Stage Build

공통 규칙:

* 새 프로젝트는 **Node.js 최신 LTS**, 기존 프로젝트는 쓰던 메이저의 최신 패치를 쓴다. 아래 `<LTS 버전>`은 작업할 때 [릴리스 목록](https://nodejs.org/dist/index.json)에서 확인한 버전으로 바꾼다. 태그는 패치 버전까지 적고, 재현 가능한 빌드가 필요하면 `@sha256:<digest>`까지 고정한다.
* 기본은 Debian slim이다. Alpine은 musl 빌드라 Node.js의 공식 지원 등급이 [Experimental](https://github.com/nodejs/docker-node#musl-builds-for-alpine)이고, glibc용 네이티브 모듈이 동작하지 않을 수 있다.
* lockfile에 맞는 패키지 매니저를 쓴다. `package-lock.json`이 없으면 `npm ci`는 실패한다.
* 컨테이너의 HEALTHCHECK는 `/health/live`(프로세스만)를 본다. unhealthy 컨테이너를 교체하는 플랫폼(ECS, Swarm 등)에서 DB 장애 때문에 멀쩡한 앱까지 재시작되면 안 되기 때문이다.

### npm

```dockerfile
# Stage 1: Build
FROM node:<LTS 버전>-trixie-slim AS builder
WORKDIR /app

COPY package.json package-lock.json ./
# --ignore-scripts: 의존성의 설치 스크립트를 실행하지 않는다.
# 컴파일이 필요한 네이티브 모듈이 있으면 그 패키지만 npm rebuild <패키지>
RUN npm ci --ignore-scripts

COPY . .
RUN npm run build
RUN npm prune --omit=dev --ignore-scripts

# Stage 2: Production
FROM node:<LTS 버전>-trixie-slim AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3000

# 필요한 파일만 복사
COPY --from=builder /app/dist ./dist
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/package.json ./

# 보안: 공식 이미지에 들어 있는 non-root 사용자 (uid 1000)
USER node

EXPOSE 3000

# slim 이미지에는 wget·curl이 없으므로 node로 확인한다. 포트는 위의 PORT와 맞춘다
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/health/live').then((r) => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]

# npm start가 아니라 node를 직접 실행해야 SIGTERM이 앱에 전달된다
CMD ["node", "dist/server.js"]
```

### pnpm

최근 Node.js 배포본에는 corepack이 들어 있지 않다. `corepack enable`에 기대지 않고 pnpm을 버전 고정으로 설치한다.

```dockerfile
FROM node:<LTS 버전>-trixie-slim AS base
RUN npm install --global pnpm@<package.json의 packageManager에 적힌 버전>
WORKDIR /app

# Stage 1: Build
FROM base AS builder
# pnpm 설정이 pnpm-workspace.yaml에 있으므로 함께 복사한다 (파일이 없는 프로젝트면 뺀다)
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY . .
RUN pnpm run build

# Stage 2: 운영 의존성만 따로 설치
FROM base AS prod-deps
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --prod --frozen-lockfile --ignore-scripts

# Stage 3: Production — pnpm이 없는 이미지에서 시작한다
FROM node:<LTS 버전>-trixie-slim AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV PORT=3000
COPY --from=builder /app/dist ./dist
COPY --from=prod-deps /app/node_modules ./node_modules
COPY package.json ./
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/health/live').then((r) => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "dist/server.js"]
```

> 모노레포에서 앱 하나만 배포할 때는 `pnpm deploy --filter=<앱> --prod <폴더>`로 그 앱의 파일과 의존성만 뽑는다([pnpm Docker 가이드](https://pnpm.io/docker)).

### PID 1과 시그널

컨테이너에서 Node.js가 PID 1이면 핸들러를 등록하지 않은 SIGTERM은 무시되고, 유예 시간이 지난 뒤 강제 종료된다. 앱에서 SIGTERM을 처리하고([Graceful Shutdown](resilience.md#graceful-shutdown)), 자식 프로세스를 띄우는 앱은 좀비 프로세스를 거두도록 `docker run --init`이나 `dumb-init`을 쓴다([권장 사항](https://github.com/nodejs/docker-node/blob/main/docs/BestPractices.md)).

### .dockerignore

```
node_modules
dist
.git
.env*
*.md
tests
coverage
.github
```

## Railway / Vercel 배포 패턴

### Railway (Backend)

```toml
# railway.toml
[build]
builder = "DOCKERFILE"
dockerfilePath = "Dockerfile"

[deploy]
healthcheckPath = "/health/ready"
healthcheckTimeout = 300
restartPolicyType = "ON_FAILURE"
restartPolicyMaxRetries = 3
overlapSeconds = 10   # 새 배포가 뜬 뒤 이전 배포를 함께 유지하는 시간
drainingSeconds = 30  # SIGTERM → SIGKILL 간격. 기본값이 0초라서 지정하지 않으면 graceful shutdown이 끝나지 못한다
```

* 값은 [스키마](https://railway.com/railway.schema.json)대로 대문자로 쓴다. 포트를 정하는 항목은 없다. 앱이 Railway가 주입하는 `PORT`에 `host: '0.0.0.0'`으로 listen해야 한다.
* 새 배포는 `healthcheckPath`가 2xx를 돌려줘야 트래픽을 받는다. 그래서 의존성까지 보는 `/health/ready`를 쓴다.
* Railway는 배포 뒤에도 같은 경로를 계속 확인하고, 거듭 실패하는 replica를 `restartPolicyType`에 따라 [재시작한다](https://docs.railway.com/deployments/healthchecks). DB가 오래 내려가면 앱도 재시작될 수 있으므로, ready 검사에는 없으면 요청을 처리할 수 없는 의존성만 넣는다.

> **Graceful Shutdown 구현**은 [resilience.md](resilience.md#graceful-shutdown)에 정식 정의가 있다. `GracefulShutdown` 클래스가 신호 처리, 트래픽 대기, 강제 종료 상한, 등록한 자원의 역순 종료를 담당한다.

Railway/컨테이너 환경에서는 BullMQ worker도 SIGTERM 시 정리해야 한다. `resilience.md`의 `GracefulShutdown`은 등록한 순서의 반대로 닫으므로, DB·Redis를 등록한 뒤 HTTP 서버를 등록하기 전에 추가한다:

```ts
gracefulShutdown.register('bullmq-worker', () => worker.close());
```

종료 순서는 ready 503 → 트래픽이 빠질 때까지 대기 → HTTP 서버 닫기 → `worker.close()` → DB·Redis 닫기다. worker보다 DB·Redis를 먼저 닫으면 처리 중이던 job이 실패한다. 강제 종료 상한은 플랫폼 유예(30초)보다 짧은 25초로 둔다.

### Vercel (Frontend + Serverless)

`vercel.json` (JSON이므로 주석을 넣지 않는다):

```json
{
  "buildCommand": "npm run build",
  "outputDirectory": ".next",
  "framework": "nextjs",
  "regions": ["icn1"],
  "headers": [
    {
      "source": "/api/(.*)",
      "headers": [
        { "key": "Cache-Control", "value": "no-store" }
      ]
    }
  ]
}
```

## 실무 체크리스트

### 배포 전

* [ ] Migration이 backward compatible한가?
* [ ] Feature flag로 새 기능을 제어할 수 있는가?
* [ ] `/health/live`와 `/health/ready`가 동작하고, 플랫폼 설정의 경로와 같은가?
* [ ] Rollback 계획이 있는가?
* [ ] 환경 변수가 모든 환경에 설정되었는가?

### 배포 후

* [ ] Health check 통과 확인
* [ ] Error rate 모니터링 (배포 전 대비)
* [ ] Latency 변화 확인
* [ ] 주요 기능 smoke test
* [ ] 로그에 이상 없는지 확인

### 원칙

1. **작게, 자주 배포**: 큰 배포 = 큰 위험
2. **Feature flag 활용**: 배포 ≠ 릴리즈
3. **자동화**: 수동 배포는 실수의 원인
4. **Rollback은 항상 가능하게**: 1분 이내 rollback
5. **Canary 먼저**: 전체 배포 전 소수에게 검증

---

## Related

- [architecture.md](architecture.md) — Plugin 기반 모듈 구조
- [observability.md](observability.md) — 프로덕션 로깅·모니터링
- [resilience.md](resilience.md) — Graceful Shutdown·헬스체크
- [security.md](security.md) — 환경 변수 관리·시크릿
