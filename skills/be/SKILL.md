---
name: be
description: >
  백엔드 도메인 knowledge. 고치기 쉬운 서버 코드의 구조·아키텍처·코드 품질 기준과
  Node.js/TypeScript 구현 패턴 — Fastify 또는 NestJS framework variant 지원,
  PostgreSQL/Drizzle ORM, Redis, BullMQ, Pino, Vitest 공통 stack.
  서버 코드 구조 설계, 리팩토링, 코드 리뷰, API 설계, DB 스키마/쿼리, 인증/보안, 캐싱, 메시지 큐, 동시성, 분산 시스템, 마이크로서비스,
  성능 최적화, 장애 대응, 배포, 모니터링 시 활성화.
  사용자가 API endpoint, 서비스·모듈 분리, 서버 코드 정리, DB 스키마, 쿼리 최적화, 인증 플로우, 캐시 전략, 큐 처리,
  배포 파이프라인, 서버 에러를 언급하면 반드시 이 스킬을 활성화하라.
  명시적으로 '백엔드'라고 말하지 않더라도 서버 사이드 로직, 인프라,
  .controller.ts/.service.ts/.module.ts/.guard.ts/.pipe.ts/.interceptor.ts (NestJS) 또는
  Fastify plugin·setErrorHandler·app.inject (Fastify) 코드를 다루는 작업이면 활성화한다.
---

# BE Domain Knowledge

이 skill은 두 framework variant(**Fastify**, **NestJS**)를 지원한다. NestJS 11 프로젝트에서 다른 점은 각 문서에 표시돼 있다.
모든 BE 작업은 **framework 결정 → 해당 variant 디렉토리 + 공통 파일 Read** 순서로 진행한다.

## Framework Selection (필수: 작업 시작 전 결정)

**모든 BE 작업의 첫 단계는 framework를 결정하는 것이다.** Framework가 결정되어야 어느 디렉토리의 파일을 우선 읽을지 정해진다.

### 결정 규칙

1. **기존 프로젝트 (코드베이스가 이미 존재)** — 프로젝트의 framework를 자동으로 따른다.

   판별 순서:
   1. `package.json`의 `dependencies` / `devDependencies` 검사 (모노레포면 루트가 아니라 작업 대상 앱의 `package.json`)
      - `@nestjs/core` 존재 → **NestJS**
      - `fastify` 존재 (and `@nestjs/*` 부재) → **Fastify**
      - 둘 다 존재 → 사용자에게 확인 (예: 마이그레이션 중일 수 있음)
      - 둘 다 부재 → 이 프로젝트는 다른 스택이다. 아래 4번을 따른다
   2. 파일명 패턴 확인 (보조 신호)
      - `*.module.ts`, `*.controller.ts`, `*.guard.ts`, `*.pipe.ts`, `*.interceptor.ts`, `*.filter.ts` → NestJS
      - `fastify.register(...)`, `setErrorHandler`, `app.inject(...)` 호출 → Fastify
   3. 1·2가 모순되면 사용자에게 확인 (혼합 사용 가능성)

2. **새 프로젝트 (코드베이스가 없거나 빈 상태)** — **반드시 사용자에게 물어본다.** 추측 금지.

   질문 템플릿:
   ```
   이 프로젝트는 어느 BE framework를 사용하시겠습니까?
   - Fastify: 가벼운 plugin 기반, 유연성 우선, 직접 구조 설계
   - NestJS: opinionated DI 컨테이너, 데코레이터 기반, 엔터프라이즈 패턴 내장
   ```

3. **결정 후** — 해당 framework variant 디렉토리(`fastify/` 또는 `nestjs/`)의 파일을 우선 참조하고, framework-agnostic 지식은 `be/` 루트 파일에서 가져온다. 양쪽 모두 같은 skill 내부이므로 cross-link는 상대 경로로 작동한다.

4. **Fastify도 NestJS도 아닌 기존 프로젝트** (다른 Node.js 서버, 다른 언어 포함) — 프로젝트의 기존 스택, 코드 패턴, CLAUDE.md를 따른다. 이 skill에서는 태스크에 맞는 **공통 파일만** 골라 원칙(트랜잭션, 인가, 멱등성, 재시도, 검증 등)을 참고하고, 코드는 그 프로젝트의 언어와 라이브러리로 쓴다. Fastify·NestJS·Drizzle·BullMQ·Zod 도입이나 폴더·계층 구조의 변경은 사용자가 요청할 때만 한다. `code-quality.md`의 판단 질문은 언어와 무관하게 쓸 수 있다. 기존 규칙과 어긋나는 구조를 들이면 유지보수할 사람이 두 방식을 함께 떠안기 때문이다.

5. **Fastify나 NestJS지만 ORM·테스트·검증 도구가 이 skill과 다른 기존 프로젝트** (Prisma, TypeORM, Jest, class-validator 등) — 쓰고 있는 도구를 그대로 쓴다. Drizzle·Vitest·Zod 예시에서는 구조와 원칙(규칙 분리, 트랜잭션 범위, 인가 조건, 테스트 대상)만 가져오고, API는 그 도구의 공식 문서로 확인한다. `nestjs/drizzle-integration.md`처럼 쓰지 않는 도구만 다루는 문서는 읽지 않는다. 도구 교체는 사용자가 요청할 때만 한다.

### Framework-agnostic vs Framework-specific 분류

| 카테고리 | 위치 | 비고 |
|---|---|---|
| Framework-agnostic (공통) | `be/*.md` | DB·캐시·성능·동시성·시스템 설계 등 framework와 무관한 지식 |
| Fastify variant | `be/fastify/*.md` | Plugin·setErrorHandler·app.inject 등 Fastify 고유 API |
| NestJS variant | `be/nestjs/*.md` | Module·Controller·Guard·DI 등 NestJS 고유 API |

---

## 핵심 원칙

**좋은 백엔드 코드는 이해하기 쉽고 변경하기 쉬운 코드다. 구조는 업무 규칙의 복잡도만큼만 둔다.**

- **코드 품질 4원칙**: 가독성·예측 가능성·응집도·결합도. 판단 질문과 리뷰 점검표는 `code-quality.md`에 있다
- **처음부터 지킬 것**
  - 폴더는 기능별로 나눈다(`src/modules/<기능>/`). `services/`·`repositories/`처럼 역할로 나눈 최상위 폴더를 만들지 않는다. 기존 프로젝트는 그 프로젝트의 구조를 따른다
  - 요청 처리, 업무 규칙, 쿼리를 한 함수에 섞지 않는다. 계산과 판단은 DB와 HTTP를 모르는 순수 함수로 뺀다
  - 다른 기능의 데이터는 조회는 직접 해도 되고, 변경은 그 기능의 서비스를 부른다. 한 트랜잭션이면 `tx`를 넘긴다
- **신호가 보이면 그 기능만 올릴 것**: 서비스 함수 → 순수 규칙 함수 → 상태를 다루는 규칙을 한곳으로 → Aggregate. DDD·인터페이스·CQRS는 기본값이 아니다. 신호표는 `code-quality.md` 2절에 있다
- **운영 원칙**: 안정성(timeout·재시도·graceful shutdown), 확장성(stateless), 관찰 가능성(구조화 로그·메트릭), 보안(모든 입력 검증과 인가를 처음부터)
- 기술 스택 (공통): TypeScript strict, Node.js, PostgreSQL, Drizzle ORM, Redis, BullMQ, Pino, Vitest, Zod (`z.email()`·`z.url()`·`z.uuid()` 최상위 함수와 `error` 파라미터를 쓴다. `z.string().email()`·`message`는 deprecated). 기존 프로젝트가 다른 도구를 쓰면 결정 규칙 5번을 따른다
- 기술 스택 (framework): Fastify **또는** NestJS — 위 Framework Selection 규칙으로 결정한다
- 버전: 새 프로젝트는 최신 안정판, 기존 프로젝트는 설치된 버전 — 아래 [버전 규칙](#버전-규칙)
- API 계약: RFC 9457 Problem Details 표준, Breaking change는 versioning
- 안티패턴
  - 구조: 한 파일에 요청 처리·규칙·쿼리를 모두 쓰기, 같은 규칙을 여러 곳에 쓰기, 규칙을 `WHERE` 조건에 숨기기, 전달만 하는 계층, 구현 하나뿐인 인터페이스
  - 운영: Happy path만 구현, 추측 기반 최적화, "나중에 보안 처리", 로그 없는 시스템

### 버전 규칙

- **새 프로젝트는 최신 안정판을 쓴다.** 기억하는 최신 버전은 이미 지난 것일 수 있으므로 `npm view <패키지> version`으로 확인하고 설치한다. Node.js는 최신 LTS([릴리스 목록](https://nodejs.org/dist/index.json)에서 `lts`가 `false`가 아닌 첫 항목), DB·Redis 서버는 호스팅이 제공하는 최신 안정 메이저를 쓴다.
- **함께 쓰는 패키지끼리 `peerDependencies`가 맞는지 본다.** 새 메이저를 아직 지원하지 않는 패키지가 있으면 그 패키지를 대신할 방법을 먼저 찾는다. 없으면 모두가 지원하는 가장 높은 버전을 쓰고 사용자에게 알린다.
- **기존 프로젝트는 `package.json`과 lockfile에 설치된 버전을 따른다.** 업그레이드는 요청받을 때만 한다. 취약한 버전인지는 패키지 매니저의 `audit`으로 확인하고, 해당하면 사용자에게 알린다.
- **설치된 버전이 아래 기록과 메이저(0.x는 마이너)가 다르거나 예시의 API가 설치된 타입에 없으면**, context7이나 공식 문서로 확인하고 공식 문서를 우선한다.

> 예시를 확인한 버전(기록일 뿐 권장 버전이 아니다): Node.js 24, Fastify 5, NestJS 12(차이는 11), PostgreSQL 16, Redis 7, Drizzle ORM 0.45, BullMQ 6, Zod 4, Vitest 5, Sentry 11

---

## 태스크-지식 매핑

매핑 테이블의 참조 파일에는 이 스택에서 검증된 패턴, 안티패턴, 버전별로 달라진 API가 담겨 있다.
이를 읽지 않으면 규칙이 여러 곳에 흩어진 구조, 인가 누락, 이벤트 유실, 제거된 API 사용처럼 겉으로는 동작하지만 나중에 비용이 되는 코드를 만들기 쉽다.
**코드를 작성하거나 리뷰하기 전에 아래 매핑 테이블에서 태스크에 해당하는 파일을 반드시 Read하라.** 읽은 뒤에는 [파일 배치표](#코드를-쓰기-전-파일-배치표)를 쓰고 구현한다.

**기본 경로**: `~/.claude/skills/be/` — 아래 테이블의 파일명 앞에 이 경로를 붙여서 Read한다.
공통 파일은 그대로(`database.md`), Fastify variant는 `fastify/architecture.md`, NestJS variant는 `nestjs/architecture.md` 형태로 표기한다.

### Framework-agnostic 태스크 (framework 무관)

| 태스크 유형 | 판단 기준 | Read할 파일 |
|---|---|---|
| API 계약 설계 | 리소스·status code·에러 형식·버전·페이지네이션 결정 | `api-design.md` |
| 모듈 경계/계층 구조 | 기능별 폴더·계층 책임·기능 사이의 호출·모노레포·내부 이벤트 | `architecture.md` + `code-quality.md` |
| 리팩토링/코드 구조 개선 | 긴 함수·흩어진 규칙·섞인 쿼리 정리, 기능 추가 전 구조 정리 | `code-quality.md` + `architecture.md` + `testing.md` |
| 코드 리뷰 | 바뀐 코드의 구조와 품질 평가 | `code-quality.md` + 바뀐 영역에 해당하는 행의 파일 |
| 복잡한 업무 규칙 모델링 | `code-quality.md` 2절에서 Aggregate 신호가 보인 기능, 외부·레거시 모델과의 연결 | `domain-driven-design.md` + `concurrency.md` |
| DB 스키마/쿼리 | 테이블 설계·마이그레이션·raw 쿼리 | `database.md` + `postgresql.md` |
| Drizzle ORM 작업 | ORM 스키마·쿼리 빌더·관계 정의 | `drizzle-orm.md` + `database.md` |
| 성능 최적화 | 응답 시간·쓰루풋·병목 해결 | `performance.md` + `nodejs-internals.md` + `postgresql.md` |
| 캐싱 | Redis·캐시 전략·무효화 정책 | `caching.md` + `performance.md` |
| 메시지 큐 (core) | BullMQ Worker·Queue·Job 정의 | `message-queues.md` + `distributed-systems.md` |
| 동시성/락 | 레이스 컨디션·트랜잭션·락 전략 | `concurrency.md` + `database.md` |
| 시스템 설계 | 대규모 아키텍처·서비스 간 통신 | `system-design.md` + `distributed-systems.md` + `microservices.md` |
| 마이크로서비스 (이론) | 서비스 분리·통신·배포 독립성 | `microservices.md` + `message-queues.md` + `distributed-systems.md` |
| 네트워킹 | HTTP·WebSocket·프로토콜 설정 | `networking.md` |
| 배포/인프라 | CI/CD·컨테이너·환경 설정 | `deployment.md` |
| 설계 리뷰 | 아키텍처 리뷰·도메인 모델 평가 | `code-quality.md` + `domain-driven-design.md` + `data-patterns.md` + `technical-leadership.md` |
| 비용 최적화 | 인프라 비용·리소스 효율화 | `cost-optimization.md` + `performance.md` |
| 디버깅 | 프로덕션 장애 분석·heap snapshot | `debugging.md` + `observability.md` |

### Framework-specific 태스크 (Fastify ↔ NestJS variant 분기)

| 태스크 유형 | Fastify (Read할 파일) | NestJS (Read할 파일) |
|---|---|---|
| 프로젝트 구조/설계 | `code-quality.md` + `architecture.md` + `fastify/architecture.md` | `code-quality.md` + `architecture.md` + `nestjs/architecture.md` + `nestjs/providers-di.md` |
| 요청 처리 단계 (hook·guard·pipe·filter 순서) | `fastify/api-design.md`(hooks) | `nestjs/request-lifecycle.md` |
| API endpoint 설계/구현 | `code-quality.md` + `fastify/api-design.md` + `fastify/error-handling.md` | `code-quality.md` + `nestjs/controllers.md` + `nestjs/validation.md` + `nestjs/error-handling.md` |
| 인증/인가/보안 (구현) | `fastify/security.md` + `security.md` | `nestjs/security.md` + `security.md` |
| 에러 처리 (구현) | `fastify/error-handling.md` + `error-handling.md` | `nestjs/error-handling.md` + `error-handling.md` |
| 로깅/관찰성 (구현) | `fastify/observability.md` + `observability.md` | `nestjs/observability.md` + `observability.md` |
| 테스트 작성 | `fastify/testing.md` + `testing.md` | `nestjs/testing.md` + `testing.md` |
| 장애 대응 (graceful shutdown) | `fastify/resilience.md` + `resilience.md` | `nestjs/lifecycle-shutdown.md` + `resilience.md` |
| Drizzle 통합 (DI) | `drizzle-orm.md` + `fastify/architecture.md`(plugin 등록) | `nestjs/drizzle-integration.md` + `drizzle-orm.md` |
| BullMQ 통합 (DI) | `message-queues.md` + `fastify/architecture.md` | `message-queues.md` + `nestjs/providers-di.md` (`@nestjs/bullmq`의 등록 방법은 context7으로 확인) |
| API 문서화 | `fastify/api-design.md`(스키마 자동) | `nestjs/swagger.md` |
| 마이크로서비스 (구현) | `microservices.md` + `fastify/architecture.md` | `nestjs/microservices.md` + `microservices.md` |
| 검증/DTO | `fastify/api-design.md`(JSON Schema) | `nestjs/validation.md` |

### 복합 태스크

여러 유형에 해당하면 관련 행의 파일을 합집합으로 읽는다.

- **새 API endpoint (Fastify)** → `code-quality.md` + `fastify/api-design.md` + `fastify/error-handling.md` + `database.md` + `fastify/security.md` + `fastify/testing.md`
- **새 API endpoint (NestJS)** → `code-quality.md` + `nestjs/controllers.md` + `nestjs/validation.md` + `nestjs/error-handling.md` + `database.md` + `nestjs/security.md` + `nestjs/testing.md`
- **둘 이상의 기능이 데이터를 함께 바꾸는 endpoint** → 위 목록 + `architecture.md`(「기능 사이의 호출」)
- **서비스 간 통신 설계** (framework 무관) → `system-design.md` + `message-queues.md` + `networking.md` + `resilience.md`

**모든 API 구현 전 필수**: shared/api-contracts.md 확인 (FE-BE 간 계약, 존재 시) + 기존 코드 패턴 확인

---

## 코드를 쓰기 전: 파일 배치표

**업무 기능을 더하거나 바꿀 때는 코드를 쓰기 전에 아래 표를 메시지로 쓴다.** 머릿속으로만 정하면 구현하면서 가까운 파일에 계속 덧붙이게 된다.

| 파일 | 새 파일인가 | 이번에 넣거나 고칠 함수 | 이 파일을 바꾸게 만드는 업무 |
|---|---|---|---|

- 마지막 칸에는 이번 일뿐 아니라 그 파일에 이미 있는 업무도 모두 적는다
- 서비스 파일의 마지막 칸에 업무가 둘 이상이면, 이번에 더하거나 크게 고치는 업무를 [`code-quality.md` 5.6절](code-quality.md#56-이미-여러-업무가-모인-서비스에-기능을-더할-때)대로 새 서비스에 둔다. 표를 고친 뒤 그대로 구현한다

---

## Related

### 공통 (Framework-agnostic)

#### 코드 품질 & Architecture
- [code-quality.md](code-quality.md) — 코드 품질 4원칙·구조를 올리는 신호·과한 구조·리뷰 점검표
- [api-design.md](api-design.md) — 리소스 설계·status code·Problem Details·버전·페이지네이션
- [architecture.md](architecture.md) — 기능별 폴더·계층 구조·기능 사이의 호출·DI 원칙·모노레포·내부 이벤트
- [system-design.md](system-design.md) — 시스템 설계·Reverse Proxy·Load Balancer
- [microservices.md](microservices.md) — 서비스 분해·API Gateway·Service Discovery
- [distributed-systems.md](distributed-systems.md) — Consensus·멱등키·분산 락·Leader Election

#### Data Layer
- [database.md](database.md) — 스키마 설계·마이그레이션·Isolation·Connection Pool
- [postgresql.md](postgresql.md) — PostgreSQL 고유 기능·인덱스·쿼리 튜닝
- [drizzle-orm.md](drizzle-orm.md) — Drizzle schema·쿼리 빌더
- [data-patterns.md](data-patterns.md) — Event Sourcing·CQRS·CDC
- [domain-driven-design.md](domain-driven-design.md) — 신호가 보인 기능에 쓰는 Entity·Aggregate·ACL·Bounded Context

#### Runtime & Performance
- [nodejs-internals.md](nodejs-internals.md) — Event Loop·Worker Threads·Cluster·GC·Stream
- [concurrency.md](concurrency.md) — Race condition·낙관적/비관적 락·Advisory Lock·Deadlock
- [performance.md](performance.md) — N+1·메모리 누수 패턴·벤치마크·인덱스 점검 SQL
- [caching.md](caching.md) — Redis·CDN·Cache-aside
- [networking.md](networking.md) — HTTP/2·gRPC·WebSocket·SSE·DNS·TLS

#### Reliability & Operations (공통 이론)
- [resilience.md](resilience.md) — Circuit Breaker·Retry 패턴 (이론)
- [error-handling.md](error-handling.md) — 에러 분류·AppError 계층 (이론)
- [observability.md](observability.md) — Pino·OpenTelemetry (이론)
- [debugging.md](debugging.md) — Heap snapshot·프로파일링
- [security.md](security.md) — 인증·세션 폐기·인가·입력 검증·SSRF·웹훅·업로드·비밀 관리·공급망 (이론, app-level)
- [deployment.md](deployment.md) — 배포·환경 변수·헬스체크
- [message-queues.md](message-queues.md) — BullMQ·Outbox·Saga·DLQ (core)

#### Process & Cost
- [testing.md](testing.md) — Vitest·테스트 전략 (이론)
- [cost-optimization.md](cost-optimization.md) — 클라우드 비용 절감·리소스 최적화
- [technical-leadership.md](technical-leadership.md) — ADR·RFC·코드 리뷰·포스트모템 템플릿

### Fastify variant (be/fastify/)

- [fastify/architecture.md](fastify/architecture.md) — Plugin 기반 아키텍처·encapsulation
- [fastify/api-design.md](fastify/api-design.md) — Route 등록·JSON Schema·hooks
- [fastify/error-handling.md](fastify/error-handling.md) — setErrorHandler·onError·onResponse
- [fastify/security.md](fastify/security.md) — @fastify/jwt·@fastify/rate-limit·@fastify/helmet
- [fastify/observability.md](fastify/observability.md) — Fastify+Pino logger 설정·request hooks
- [fastify/resilience.md](fastify/resilience.md) — Graceful shutdown·onClose hook
- [fastify/testing.md](fastify/testing.md) — `app.inject()` 통합 테스트

### NestJS variant (be/nestjs/)

- [nestjs/architecture.md](nestjs/architecture.md) — Module·DI Container·Layered structure
- [nestjs/controllers.md](nestjs/controllers.md) — `@Controller`·`@Get/Post`·Guards·Interceptors
- [nestjs/providers-di.md](nestjs/providers-di.md) — `@Injectable`·Scope·Custom Provider
- [nestjs/request-lifecycle.md](nestjs/request-lifecycle.md) — Middleware → Guard → Interceptor → Pipe → Filter
- [nestjs/security.md](nestjs/security.md) — 전역 인증 guard·RolesGuard·토큰 회전·소유권 조회
- [nestjs/error-handling.md](nestjs/error-handling.md) — `@Catch`·ExceptionFilter·HttpException
- [nestjs/validation.md](nestjs/validation.md) — class-validator·DTO·ValidationPipe·StandardSchemaValidationPipe
- [nestjs/testing.md](nestjs/testing.md) — `Test.createTestingModule`·E2E with `supertest`
- [nestjs/observability.md](nestjs/observability.md) — nestjs-pino·@nestjs/terminus·OpenTelemetry
- [nestjs/lifecycle-shutdown.md](nestjs/lifecycle-shutdown.md) — `OnModuleDestroy`·`enableShutdownHooks`
- [nestjs/microservices.md](nestjs/microservices.md) — `@nestjs/microservices`·Transport·Pattern
- [nestjs/drizzle-integration.md](nestjs/drizzle-integration.md) — Drizzle을 NestJS Provider로 등록
- [nestjs/swagger.md](nestjs/swagger.md) — `@nestjs/swagger`·OpenAPI 자동 생성
