# my-harness

Claude Code 개인 하네스 설정 저장소.

에이전트, 스킬, 커맨드, 훅, 플러그인, 글로벌 설정을 포함한다.

## 구조

```
my-harness/
├── agents/          # 서브 에이전트 정의 (15개)
├── output-styles/   # 메인 세션 규칙 (team-lead)
├── skills/          # 스킬 정의 (18개 — 도메인 7 + 범용 7 + 역할 세션 1 + workspace 3, 참조 파일 198개)
├── commands/        # 슬래시 커맨드 (2개)
├── hooks/           # 이벤트 훅 스크립트 (7개)
├── bin/             # CLI 커맨드 1개 + ~/.claude 동기화 도구(harness-sync)
├── tools/           # 보조 도구 (acceptance 배치 모드·style 배치 측정용 Playwright 러너)
├── CLAUDE.md        # 글로벌 지침
├── settings.json    # Claude Code 설정
└── keybindings.json # 키 바인딩
```

## 메인 세션 규칙 (output-styles/)

메인 세션은 기본 Claude Code다. `output-styles/team-lead.md`가 위임·계획·QA gate·판정 규칙을 더하고, `settings.json`의 `"outputStyle": "team-lead"`가 이 규칙을 켠다. output style은 메인 대화에만 적용되고 서브 에이전트에는 들어가지 않는다([공식 문서](https://code.claude.com/docs/en/output-styles)).

## 에이전트 (15)

[oh-my-opencode](https://github.com/anthropics/oh-my-opencode)의 에이전트 시스템을 벤치마킹하여 구성했다.

### 코어 에이전트

| 파일 | 모델 | 설명 |
|---|---|---|
| `planner.md` | fable | 전략적 작업 계획 수립 (구현 없음 — effort high) |
| `pre-planner.md` | opus | 사전 요구사항 분석, 모호성 식별 (effort xhigh) |
| `plan-reviewer.md` | sonnet | 계획 검토 및 검증 (effort high) |
| `oracle.md` | opus | 아키텍처 설계, 고난이도 디버깅 컨설팅 (effort xhigh) |
| `analyzer.md` | sonnet | 코드베이스 분석 (read-only — effort medium) |
| `librarian.md` | opus | 외부 문서/OSS 검색, 공식 문서 참조 |
| `search.md` | haiku | 빠른 팩트 조회, 파일/경로 검색 |
| `media-reader.md` | sonnet | PDF, 이미지 등 미디어 파일 해석 |

### 도메인 전문가 에이전트

| 파일 | 모델 | 설명 |
|---|---|---|
| `fe-dev.md` | opus | 시니어 프론트엔드 엔지니어 (React/Next.js, TypeScript — 캐시 1h) |
| `be-dev.md` | opus | 시니어 백엔드 엔지니어 (Node.js, PostgreSQL, API 설계 — 캐시 1h) |
| `designer.md` | sonnet | 시니어 프로덕트 디자이너 (UI/UX, 디자인 시스템) |
| `po.md` | sonnet | 시니어 프로덕트 오너 (제품 전략, PRD, 로드맵) |
| `qa.md` | sonnet | 시니어 QA 엔지니어 (테스트 전략, 자동화, 보안, `/qa-check` 역할 세션 — effort xhigh) |
| `ops-lead.md` | sonnet | 클라이언트 운영 총괄 (프로젝트 관리, CI/CD) |
| `data-analyst.md` | opus | 시니어 데이터 애널리스트 (SQL, 퍼널/코호트 분석) |

에이전트마다 기본 effort는 frontmatter `effort`에 있고, 작업별 effort는 description 끝의 `effort 기준:` 줄에 있다. 호출자는 이 기준대로 Agent `effort`를 넘긴다(규칙: `CLAUDE.md` 「Agent Effort」). 실행 중인 에이전트는 자기 effort를 바꿀 수 없고 본문은 호출자에게 보이지 않아서, 기준을 description에 둔다.

## 스킬 (17)

### 도메인 스킬 (7)

도메인 전문가 에이전트의 지식 베이스. 각 스킬은 `SKILL.md`(진입점 + 태스크-지식 매핑)와 도메인별 참조 파일로 구성된다. `SKILL.md`는 Claude Code가 트리거 조건을 판단할 때 읽고, 참조 파일은 에이전트가 태스크-지식 매핑 테이블에 따라 on-demand로 Read한다.

| 스킬 | 역할 | 참조 파일 |
|---|---|---|
| `be` | 백엔드 — 서버 코드 구조·코드 품질, Node.js/TS, PostgreSQL/Drizzle, Redis, BullMQ, Fastify / NestJS variant | 46개 |
| `fe` | 프론트엔드 — React/Next.js, 상태 관리, 성능, 테스트, 접근성 | 37개 |
| `po` | 프로덕트 오너 — 비전/전략, PRD, 우선순위, 사용자 리서치, 성장 | 24개 |
| `designer` | 디자인 — UI/UX, 디자인 시스템, 토큰, 접근성, 리서치 | 24개 |
| `qa` | QA — 테스트 전략, 자동화, 성능/보안/접근성 테스트, 정적 분석, Figma 스타일 검수 | 23개 |
| `ops-lead` | 운영 — 프로젝트 관리, 클라이언트, SLA, 프로세스 최적화 | 24개 |
| `data-analyst` | 데이터 — SQL, 퍼널/코호트 분석, A/B 테스트, 대시보드 | 24개 |

<details>
<summary><b><code>be</code> 참조 파일 (46) — framework-agnostic 26 + Fastify 7 + NestJS 13</b></summary>

#### Framework-agnostic (`be/`) — 26 files

**Architecture & Code Quality**

| 파일 | 역할 |
|---|---|
| `code-quality.md` | 가독성·예측 가능성·응집도·결합도, 구조를 올리는 신호, 리뷰 점검표 |
| `architecture.md` | 기능별 폴더·계층 분리·기능 사이의 호출·이벤트 기반 설계 |
| `api-design.md` | REST/gRPC·리소스 모델링·페이지네이션·버저닝 |
| `system-design.md` | 시스템 설계·리버스 프록시·로드 밸런서 |
| `microservices.md` | 서비스 분해·API Gateway·서비스 간 통신 |
| `distributed-systems.md` | 합의·서비스 디스커버리·idempotency |

**Data Layer**

| 파일 | 역할 |
|---|---|
| `database.md` | 트랜잭션·격리 수준·커넥션 풀 |
| `postgresql.md` | PostgreSQL 고유 기능·인덱스·쿼리 튜닝 |
| `drizzle-orm.md` | Drizzle schema·쿼리 빌더·관계 정의 |
| `data-patterns.md` | Event Sourcing·CQRS·Saga |
| `domain-driven-design.md` | Aggregate·Repository·Bounded Context (신호가 보인 기능에만) |

**Runtime & Performance**

| 파일 | 역할 |
|---|---|
| `nodejs-internals.md` | V8·Event Loop·GC |
| `concurrency.md` | Worker Threads·Cluster·비동기 처리 |
| `performance.md` | 프로파일링·메모리 누수 진단 |
| `caching.md` | Redis·CDN·Cache-aside |
| `networking.md` | HTTP/2·DNS·TLS |

**Reliability & Operations**

| 파일 | 역할 |
|---|---|
| `resilience.md` | Circuit Breaker·Retry 패턴 (이론) |
| `error-handling.md` | 에러 분류·AppError 계층 (이론) |
| `observability.md` | Pino·OpenTelemetry (이론) |
| `debugging.md` | Heap snapshot·프로파일링 |
| `security.md` | 인증·XSS·Rate Limiting (이론, app-level) |
| `deployment.md` | 배포·환경 변수·헬스체크 |
| `message-queues.md` | BullMQ·Worker·Pub/Sub (core) |

**Process & Cost**

| 파일 | 역할 |
|---|---|
| `testing.md` | Vitest·테스트 전략 (이론) |
| `cost-optimization.md` | 클라우드 비용 절감·리소스 최적화 |
| `technical-leadership.md` | 기술 리더십·의사결정 프로세스 |

#### Fastify variant (`be/fastify/`) — 7 files

| 파일 | 역할 |
|---|---|
| `architecture.md` | Plugin 기반 아키텍처·encapsulation |
| `api-design.md` | Route 등록·JSON Schema·hooks |
| `error-handling.md` | `setErrorHandler`·onError·onResponse |
| `observability.md` | Fastify + Pino logger 설정·request hooks |
| `resilience.md` | Graceful shutdown·onClose hook |
| `security.md` | `@fastify/jwt`·`@fastify/rate-limit`·`@fastify/helmet` |
| `testing.md` | `app.inject()` 통합 테스트 |

#### NestJS variant (`be/nestjs/`) — 13 files

| 파일 | 역할 |
|---|---|
| `architecture.md` | Module·DI Container·Layered structure |
| `providers-di.md` | `@Injectable`·Scope·Custom Provider |
| `controllers.md` | `@Controller`·`@Get/Post`·Guards·Interceptors |
| `request-lifecycle.md` | Middleware → Guard → Interceptor → Pipe → Filter |
| `validation.md` | class-validator·DTO·ValidationPipe |
| `security.md` | 인증 Guard·권한·refresh 토큰 회전·요청 제한 |
| `error-handling.md` | `@Catch`·ExceptionFilter·HttpException |
| `observability.md` | nestjs-pino·`@nestjs/terminus`·OpenTelemetry |
| `lifecycle-shutdown.md` | `OnModuleDestroy`·`enableShutdownHooks` |
| `drizzle-integration.md` | Drizzle을 NestJS Provider로 등록 |
| `microservices.md` | `@nestjs/microservices`·Transport·Pattern |
| `swagger.md` | `@nestjs/swagger`·OpenAPI 자동 생성 |
| `testing.md` | `Test.createTestingModule`·E2E with `supertest` |

</details>

<details>
<summary><b><code>fe</code> 참조 파일 (35)</b></summary>

**Architecture & Code Quality**

| 파일 | 역할 |
|---|---|
| `architecture.md` | 레이어·모듈 경계·단방향 의존성·Server-First |
| `code-quality.md` | 가독성·예측가능성·응집도·결합도 (4대 원칙) |
| `code-review.md` | PR 리뷰 체크리스트·품질 기준 |
| `typescript.md` | 타입 정의·제네릭·유틸 타입 |

**Components & UI**

| 파일 | 역할 |
|---|---|
| `component-patterns.md` | 합성·분리·상태 hoisting·경계 |
| `design-system.md` | TDS 패턴·공통 컴포넌트·variants |
| `figma.md` | Figma 시안 기반 화면 작업 — 읽을 프레임 범위, 화면 그림 밖 의도 수집, 정본 판정 |
| `styling.md` | Tailwind·CSS Module·스타일 가이드 |
| `forms.md` | 입력·검증·`ActionResult<T>`·Zod |
| `react-effects.md` | `useEffect`·deps·cleanup·안티패턴 |

**Data & State**

| 파일 | 역할 |
|---|---|
| `state-management.md` | Zustand·TanStack Query·URL (nuqs) |
| `state-colocation.md` | 상태 위치 결정·lift/colocate |
| `async-patterns.md` | 비동기 흐름·race condition·취소 |
| `data-fetching.md` | fetch·mutation·캐싱 전략 |
| `error-handling.md` | Error Boundary·에러 UI·로깅 |

**Performance**

| 파일 | 역할 |
|---|---|
| `performance-react-rendering.md` | React Compiler·memo·가상화·1ms 룰 |
| `performance-ssr.md` | Next.js SSR 런타임·streaming·`'use client'` 경계 |
| `build-optimization.md` | tree-shaking·code splitting·Turborepo 캐시 |
| `next-assets.md` | `next/image`·`next/font`·CLS·LCP |

**Testing**

| 파일 | 역할 |
|---|---|
| `testing.md` | 테스트 전략 개요 (항상 선행 Read) |
| `testing-vitest-setup.md` | Vitest 기본 설정·유틸 |
| `testing-component-patterns.md` | 컴포넌트 렌더링·인터랙션 |
| `testing-msw.md` | MSW 기반 네트워크 모킹 |
| `testing-nextjs.md` | RSC·라우트 핸들러·미들웨어 테스트 |
| `testing-property-based.md` | fast-check 속성 기반 테스트·뮤테이션 테스트 |
| `testing-e2e.md` | Playwright E2E 범위·로그인 재사용·플레이키 방지 (`qa`도 함께 읽음) |

**Operations**

| 파일 | 역할 |
|---|---|
| `ci-cd.md` | 빌드 파이프라인·품질 게이트 |
| `git-workflow.md` | 브랜치 전략·PR 프로세스 |
| `monitoring.md` | 에러 추적·Web Vitals |
| `analytics.md` | 사용자 행동·이벤트 트래킹 |
| `libraries.md` | 외부 패키지 도입 판단·교체 |

**Quality & Other**

| 파일 | 역할 |
|---|---|
| `accessibility.md` | 스크린리더·ARIA·키보드 네비게이션 |
| `security.md` | XSS·CSRF·인증 토큰 처리 |
| `seo.md` | 메타태그·OG·구조화 데이터 |
| `i18n.md` | 다국어·번역 키·로케일 |
| `debugging.md` | 에러 메시지 분류·재현·근본 원인 수정·재발 방지, FE 빈출 버그 패턴 |

**Vendor (`vendor/vercel/`)** — vercel 플러그인 0.50.0에서 옮긴 Next.js 레퍼런스. 스킬로 등록되지 않고(`SKILL.md` 대신 `index.md`) 필요할 때 Read한다. 어긋나 보이면 context7(`/vercel/next.js`)로 최신 문서를 확인한다.

| 파일 | 역할 |
|---|---|
| `nextjs/index.md` + `references/` (19) | App Router 파일 컨벤션·RSC 경계·Server Actions·Metadata·Image/Font |
| `next-cache-components/index.md` | `'use cache'`·`cacheLife`·`cacheTag`·PPR |
| `SOURCE.md`·`LICENSE` | 출처·변경 고지·Apache-2.0 |

</details>

<details>
<summary><b><code>po</code> 참조 파일 (24 + <code>evals/</code>)</b></summary>

**Vision & Strategy**

| 파일 | 역할 |
|---|---|
| `product-vision.md` | 장기 방향성·미션·핵심 가치 |
| `product-strategy.md` | 전략·포지셔닝·차별화 |
| `market-research.md` | 시장 규모·트렌드 조사 |
| `competitive-intelligence.md` | 경쟁사 분석·벤치마킹 |

**Discovery & Research**

| 파일 | 역할 |
|---|---|
| `product-discovery.md` | 솔루션 검증·가설 테스트 |
| `user-research.md` | 인터뷰·설문·행동 데이터 |
| `ux-principles.md` | 사용성 원칙·UX 휴리스틱 |

**Planning & Prioritization**

| 파일 | 역할 |
|---|---|
| `prd-writing.md` | PRD 템플릿·AC·스펙 문서화 |
| `prioritization.md` | RICE/ICE·백로그 정렬 |
| `roadmap.md` | 분기/연간 계획·마일스톤 |
| `decision-making.md` | 트레이드오프·Go/No-Go |
| `backlog-management.md` | 백로그 구조·그루밍 |

**Execution**

| 파일 | 역할 |
|---|---|
| `sprint-planning.md` | 스프린트 계획·회고 |
| `cross-functional.md` | 팀 간 협업 패턴 |
| `stakeholder-management.md` | 경영진·내외부 이해관계자 |

**Growth & Metrics**

| 파일 | 역할 |
|---|---|
| `growth.md` | AARRR·획득·활성화·리텐션 |
| `metrics.md` | KPI·North Star·OKR |
| `ab-testing.md` | 실험 설계·가설·성공 기준 |
| `analytics.md` | 이벤트 트래킹·분석 설계 |

**Leadership & Business**

| 파일 | 역할 |
|---|---|
| `product-leadership.md` | 팀 빌딩·문화·코칭 |
| `communication.md` | 제품 커뮤니케이션 기법 |
| `business-model.md` | 수익 구조·가격·단위 경제학 |
| `startup-operations.md` | 초기 제품·PMF·린 실행 |

**Reference**

| 파일 | 역할 |
|---|---|
| `case-studies.md` | 유사 제품·업계 사례 벤치마크 |
| `evals/evals.json` | skill-creator 트리거 eval 세트 |

</details>

<details>
<summary><b><code>designer</code> 참조 파일 (24)</b></summary>

**Foundations (Visual)**

| 파일 | 역할 |
|---|---|
| `color-theory.md` | 색상 팔레트·대비·의미 체계 |
| `typography.md` | 타입 스케일·행간·계층 |
| `layout-grid.md` | 그리드·정렬·여백 시스템 |
| `responsive-design.md` | 브레이크포인트·모바일 우선 |

**Design System**

| 파일 | 역할 |
|---|---|
| `design-system.md` | shadcn/ui·Radix·토큰 기반 |
| `design-tokens.md` | Color·Spacing·Radius·Motion 토큰 |
| `shadcn-patterns.md` | shadcn 컴포넌트 합성·커스텀 |
| `component-design.md` | 개별 컴포넌트·variants·상태 |

**Interaction & Flow**

| 파일 | 역할 |
|---|---|
| `interaction-design.md` | 애니메이션·전환·마이크로인터랙션 |
| `user-flows.md` | 태스크 플로우·결정 분기 |
| `wireframing.md` | 저해상도 구조·스케치 |
| `information-architecture.md` | 정보 구조·네비게이션 체계 |

**Forms & UX Writing**

| 파일 | 역할 |
|---|---|
| `form-design.md` | 필드·유효성·에러 메시지 |
| `ux-writing.md` | 마이크로카피·톤앤매너 |
| `design-critique.md` | 디자인 리뷰·품질 평가 |

**Research & Process**

| 파일 | 역할 |
|---|---|
| `ux-research.md` | 유저 리서치·인사이트 도출 |
| `design-process.md` | 디자인 프로세스·이터레이션 |
| `design-principles.md` | 디자인 원칙·판단 기준 |

**Accessibility & Inclusion**

| 파일 | 역할 |
|---|---|
| `accessibility.md` | WCAG·ARIA·키보드·스크린리더 |
| `inclusive-design.md` | 포용 디자인·다양성 고려 |

**Specialized**

| 파일 | 역할 |
|---|---|
| `data-visualization.md` | 차트·테이블·데이터 표현 |
| `ai-design.md` | AI 인터랙션·프롬프트 UI·피드백 |

**Handoff & Leadership**

| 파일 | 역할 |
|---|---|
| `developer-handoff.md` | 스펙 전달·구현 가이드 |
| `design-leadership.md` | 디자인 팀 운영·문화 |

</details>

<details>
<summary><b><code>qa</code> 참조 파일 (24 + <code>evals/</code>)</b></summary>

**Strategy & Planning**

| 파일 | 역할 |
|---|---|
| `test-strategy.md` | 리스크 기반 우선순위·전략 문서 목차 (커버리지 수치는 fe/be threshold) |
| `test-planning.md` | 범위 템플릿·완료 기준·시간 부족 시 검증 순서 |
| `test-design.md` | 기법 선택 표·엣지 케이스 체크리스트 |
| `regression-strategy.md` | 회귀 범위·스위트 관리·장애 후 재발 방지 기록 |

**Unit & Integration**

| 파일 | 역할 |
|---|---|
| `unit-testing.md` | 단위 테스트 판별 기준 (작성 규칙은 fe/be testing) |
| `integration-testing.md` | 통합 범위(실제 연결 vs 대역)·확인 항목 |
| `test-automation-architecture.md` | 테스트 코드 품질 규칙·린트 |

**E2E & Exploratory**

| 파일 | 역할 |
|---|---|
| `visual-testing.md` | 스크린샷 증거 규칙·시각 회귀 확인 항목 |
| `exploratory-testing.md` | 휴리스틱(SFDPOT·FEW HICCUPPS)·세션 리포트 형식 |

**Specialized Testing**

| 파일 | 역할 |
|---|---|
| `api-testing.md` | 상태 코드 매트릭스·계약 확인 항목 |
| `database-testing.md` | 마이그레이션·무결성·트랜잭션 확인 항목 |
| `performance-testing.md` | CWV·성능 예산·부하 테스트 유형 |
| `security-testing.md` | OWASP 2025 diff 체크리스트·보안 헤더·rate limit |
| `accessibility-testing.md` | 색 대비 기준·axe·키보드·스크린리더 확인 항목 |

**Platform & Environment**

| 파일 | 역할 |
|---|---|
| `mobile-testing.md` | 모바일 웹 확인 항목 (뷰포트·터치 타깃·네트워크) |
| `ci-cd-testing.md` | CI 설정 변경 리뷰 체크리스트 |
| `test-environments.md` | 검증 환경 인수 시 확인 항목 (격리·시드·환경 변수) |

**Code Quality & Review**

| 파일 | 역할 |
|---|---|
| `code-review.md` | 리뷰 관점별 확인처·성능·엣지 케이스·테스트 |
| `type-safety.md` | diff 타입 점검 (규칙은 fe/typescript) |
| `static-analysis.md` | lint·typecheck·test 실행·실패 분류·diff 점검 |
| `figma-style-audit.md` | Figma 시안 ↔ 구현 토큰 값 대조(오차 0) — style 역할 지식 |

**Operations**

| 파일 | 역할 |
|---|---|
| `bug-management.md` | 심각도(qa-check 4단계)·우선순위·버그 리포트 형식 |
| `qa-metrics.md` | DER·MTTR 등 정의·데이터 출처 규칙 |

</details>

<details>
<summary><b><code>ops-lead</code> 참조 파일 (24)</b></summary>

**Strategy & Planning**

| 파일 | 역할 |
|---|---|
| `operational-strategy.md` | 운영 전략·장기 방향성 |
| `project-planning.md` | 프로젝트 계획·일정 관리 |
| `resource-allocation.md` | 리소스 배분·우선순위 |
| `scaling-operations.md` | 운영 스케일링·성장 대응 |

**Sprint & Coordination**

| 파일 | 역할 |
|---|---|
| `agile-methodology.md` | 애자일·스크럼·칸반 |
| `team-coordination.md` | 팀 간 조율·협업 |
| `meeting-facilitation.md` | 미팅 진행·의사결정 촉진 |

**Client Operations**

| 파일 | 역할 |
|---|---|
| `client-onboarding.md` | 클라이언트 온보딩 프로세스 |
| `client-communication.md` | 정기/비정기 커뮤니케이션 |
| `sla-management.md` | SLA 정의·모니터링·대응 |
| `escalation-handling.md` | 에스컬레이션 처리 절차 |
| `stakeholder-updates.md` | 이해관계자 보고 |

**Content Operations**

| 파일 | 역할 |
|---|---|
| `content-qc.md` | 콘텐츠 품질 검증 |
| `content-workflow.md` | 콘텐츠 제작 파이프라인 |
| `content-performance.md` | 콘텐츠 성과 분석 |
| `editorial-calendar.md` | 편집 일정·발행 계획 |

**Reporting**

| 파일 | 역할 |
|---|---|
| `kpi-dashboards.md` | KPI 대시보드 설계 |
| `performance-reporting.md` | 성과 리포팅 주기·포맷 |
| `executive-summaries.md` | 임원용 요약 보고 |

**Process & Risk**

| 파일 | 역할 |
|---|---|
| `process-optimization.md` | 프로세스 개선·병목 제거 |
| `automation-tools.md` | 자동화 도구·스크립팅 |
| `documentation-standards.md` | 문서화 표준·템플릿 |
| `risk-management.md` | 리스크 식별·완화 계획 |
| `vendor-management.md` | 벤더 선정·관리 |

</details>

<details>
<summary><b><code>data-analyst</code> 참조 파일 (24)</b></summary>

**SQL & Query**

| 파일 | 역할 |
|---|---|
| `advanced-sql.md` | 윈도우 함수·CTE·고급 패턴 |
| `window-functions.md` | 윈도우 함수 심화 |
| `query-optimization.md` | 실행 계획·인덱스·튜닝 |

**Statistics**

| 파일 | 역할 |
|---|---|
| `descriptive-stats.md` | 기술 통계·분포·요약 |
| `hypothesis-testing.md` | 가설 검정·p-value |
| `regression.md` | 회귀 분석·해석 |
| `time-series.md` | 시계열 분석·계절성 |
| `causal-inference.md` | 인과추론·DiD·IV |

**Experimentation & Analysis**

| 파일 | 역할 |
|---|---|
| `ab-testing-stats.md` | A/B 테스트 통계·검정력 |
| `cohort-analysis.md` | 코호트 분석·리텐션 곡선 |
| `funnel-analysis.md` | 퍼널 분석·전환 진단 |
| `product-metrics.md` | 제품 지표 정의·해석 |

**Data Engineering**

| 파일 | 역할 |
|---|---|
| `etl-pipelines.md` | ETL/ELT 파이프라인 설계 |
| `dbt-patterns.md` | dbt 모델 패턴·테스트 |
| `data-warehousing.md` | DW 설계·차원 모델링 |
| `data-modeling.md` | 데이터 모델링 원칙 |

**Data Quality**

| 파일 | 역할 |
|---|---|
| `data-cleaning.md` | 결측치·이상치 처리 |
| `data-quality.md` | 품질 차원·모니터링 |
| `data-validation.md` | 검증 규칙·계약 |

**ML & Tools**

| 파일 | 역할 |
|---|---|
| `machine-learning-basics.md` | ML 기초·모델 선택 |
| `pandas-numpy.md` | pandas/numpy 패턴 |

**Visualization & Communication**

| 파일 | 역할 |
|---|---|
| `dashboard-design.md` | 대시보드 설계 원칙 |
| `data-visualization.md` | 차트 선택·시각화 |
| `storytelling-with-data.md` | 데이터 스토리텔링 |

</details>

### 범용 스킬 (7)

| 스킬 | 역할 |
|---|---|
| `claude-md-writing` | CLAUDE.md·AGENTS.md·`.claude/rules/*.md`를 처음부터 짧게 쓰기 위한 기준. 줄마다 묻는 판별 질문, 파일 구조 템플릿, 문장 기본형(`[조건]이면 [행동]한다. [이유].`)과 내용별 대체 형식, 공식 문서·연구 근거(`references/evidence.md`). `claude-md-guard.py` 훅이 적용을 보장한다 |
| `commit-convention` | Conventional Commits + Tim Pope + Chris Beams 기반 Git 커밋 컨벤션 |
| `find-skills` | `npx skills` CLI로 오픈 스킬 생태계 검색 및 설치 지원 |
| `planning-workflow` | 도메인 스페셜리스트의 "플랜 모드" 트리거 시 표준 계획 수립 5단계 워크플로우 |
| `mcp-builder` | MCP(Model Context Protocol) 서버 설계 및 구축 가이드 (Python/Node — TypeScript는 SDK v2 기본, v1은 기존 프로젝트용) |
| `remotion-best-practices` | Remotion(React 비디오) 개발 베스트 프랙티스 (30개+ 규칙) |
| `web-design-guidelines` | Vercel Web Interface Guidelines 기반 UI 접근성·UX 가이드. 네트워크에서 받지 않고 특정 커밋에 고정한 사본(`references/command.md`, SHA-256 명시, MIT `LICENSE` 동봉)을 읽는다 |

PDF·PPTX 처리는 claude.ai 계정 스킬(`anthropic-skills:pdf`, `anthropic-skills:pptx`)을 쓴다. 이 스킬은 그 계정으로 로그인한 환경에만 내려오므로 저장소에는 없다. 프론트엔드 디자인 가이드는 `frontend-design` 플러그인이 맡는다.

### 역할 세션 스킬 (1)

| 스킬 | 역할 |
|---|---|
| `qa-check` | `/qa-check <review\|style\|acceptance\|gate> key=value…` — `qa` 에이전트를 역할별 포크 세션으로 띄운다. gate는 다른 역할 세션을 띄우지 않고, 재사용할 리포트가 없으면 BLOCKED와 함께 실행 명령을 돌려준다(팀 리드가 acceptance를 background로 먼저 돌린다 — `output-styles/team-lead.md` 「QA gate 절차」). 수정 뒤 재검증은 `rerun-of=<직전 리포트>`로 직전 결과를 이어 쓴다(review는 바뀐 파일만, acceptance는 직전 시나리오·spec을 복사해 전체 재실행). `references/`에 역할 문서, `scripts/`에 판정·스타일 비교 스크립트(Node 내장 모듈), `assets/`에 리포트 템플릿과 acceptance 배치 모드용 spec·config 템플릿, `evals/`에 fixture 앱과 eval |

### 워크스페이스 (3)

`skill-creator` 플러그인이 스킬 트리거 정확도를 평가할 때 생성하는 산출물(eval 입출력, grading, benchmark, skill snapshot 등). 각 워크스페이스는 대응되는 스킬의 트리거 품질을 측정한 데이터다.

| 디렉터리 | 대응 스킬 | 구성 |
|---|---|---|
| `fe-workspace/` | `fe` | `evals/`, `iteration-1/` (eval-0~2: component-building, code-review, test-writing) |
| `fe-performance-workspace/` | `fe` (performance) | `evals/`, `iteration-1/` (eval-0~2: ssr-boundary, react-compiler-memo, code-splitting) |
| `po-workspace/` | `po` | `iteration-1/` (eval-0~2: prd-writing, prioritization-rice, implicit-feature-decision), `skill-snapshot/` |

## 플러그인 (10 + 비활성 1)

`settings.json`의 `enabledPlugins`에 선언. Claude Code가 자동으로 설치/업데이트한다.

| 플러그인 | 용도 |
|---|---|
| `superpowers` | 스킬 시스템 자동 평가/활성화 |
| `context7` | 라이브러리 공식 문서 실시간 검색 |
| `code-review` | 멀티 에이전트 기반 PR 코드 리뷰 |
| `feature-dev` | 탐색→설계→구현→리뷰 기능 개발 워크플로우 |
| `frontend-design` | 새 UI를 만들거나 바꿀 때의 미적 방향·타이포그래피 가이드 |
| `skill-creator` | 스킬 생성·테스트·평가·개선 루프 |
| `typescript-lsp` | TypeScript LSP 연동 (타입 진단, 자동 완성) |
| `playwright` | Playwright 브라우저 자동화 테스트 |
| `github` | GitHub MCP 서버 (이슈·PR·레포 관리) |
| `vercel` | **비활성**(`false`) — 토큰 절감. 필요한 Next.js 문서 2개는 `skills/fe/vendor/vercel/`로 이전 |
| `figma` | Figma MCP 서버 (시안 변수·디자인 컨텍스트 조회, `/qa-check style`이 사용) |

## 커맨드 (2)

| 커맨드 | 설명 |
|---|---|
| `/init-deep` | 계층적 CLAUDE.md 자동 생성 |
| `/ulw-loop` | Oracle 검증 기반 자기 참조 개발 루프 |

## 훅

`settings.json`의 `hooks`에 실제로 등록된 항목 기준이다.

| 훅 | 이벤트 | 역할 |
|---|---|---|
| `ask-before-delete.py` | `PreToolUse`(matcher `Bash`) | 명령을 자체 파서로 쪼개 실제로 실행되는 삭제만 판정한다(따옴표·주석·문서용 heredoc 속 글자는 삭제로 보지 않는다). **통과**: 코드·쓰레기 파일, AI 산출물(`.orchestrator/`에서 worktree `wt*` 제외, 세션 scratchpad), `/tmp` 하위, 빌드 산출물 폴더, git으로 되살릴 수 있는 파일, `mv … ~/.Trash/`. **차단**: 그 밖의 `rm`(휴지통으로 옮기라고 알린다), 휴지통에 같은 이름이 있는 이동. **질문**: 비밀값·키·DB·lock 파일, DB 초기화·WHERE 없는 DELETE·UPDATE, Docker 볼륨·클라우드·GitHub 리소스 삭제, `git push --force`처럼 위험하거나 되돌릴 수 없는 것. 안전한 삭제라도 다른 명령이 섞이면 답하지 않고 권한 모드의 판정에 맡긴다. `rm`·`rmdir`·`unlink`·`find -delete`·휴지통 이동은 `permissions.ask`에 두지 않는다(훅이 허용해도 다시 묻게 된다) |
| `claude-md-guard.py` | `PreToolUse`·`PostToolUse`(matcher `Write\|Edit`) | 대상은 `CLAUDE.md`·`CLAUDE.local.md`·`AGENTS.md`·`.claude/rules/*.md`. 쓰기 전: 그 세션(서브에이전트면 자기 기록 `subagents/agent-<id>.jsonl`)에 `claude-md-writing` 스킬을 읽은 흔적이 없으면 세션·에이전트·파일마다 한 번 거부하고 스킬을 읽고 다시 쓰게 한다. PreToolUse 시점엔 내용이 이미 정해져 알림만으로는 그 쓰기를 못 바꾸기 때문이다. 쓴 뒤: 200줄 이상이거나 강조어가 있으면 줄 수·위치를 `additionalContext`로 알린다. Bash로 쓰는 경우는 잡지 못한다. 테스트 `hooks/test/test_claude_md_guard.py` |
| `claude-remote-notification.sh` | `Notification` | 원격 알림 전송 |
| 인라인 `osascript` | `Notification` | macOS 로컬 알림 |
| `claude-remote-session-start.sh` | `SessionStart` | 세션 시작 알림 |
| `claude-remote-stop.sh` | `Stop` | 세션 종료 알림 |

### 에이전트 frontmatter 훅

| 훅 | 이벤트 | 등록 위치 | 역할 |
|---|---|---|---|
| `qa-gate-subagent-stop.sh` | `SubagentStop`(frontmatter `Stop`), `PreToolUse`(matcher `SubagentHandback`) | `agents/fe-dev.md`, `agents/be-dev.md` | 첫 줄에 `QA:` 라인 없이 끝나는 fe·be 서브에이전트를 한 번 막는다. 텍스트로 끝나면 `SubagentStop`에서 차단하고(`stop_hook_active`면 통과), 보고를 `SubagentHandback`으로 넘기면 `PreToolUse`에서 보고 본문 첫 줄을 검사해 에이전트당 한 번 거부한다. `agent_type`이 `fe-dev`·`be-dev`가 아니거나(팀원 등) 입력이 깨졌으면 통과한다 |

> `hooks/` 디렉터리에는 위 스크립트 외에 `notify.sh`가 남아 있지만, 현재 `settings.json`에 등록돼 있지 않다. macOS 로컬 알림은 `notify.sh`가 아니라 `Notification` 훅에 인라인으로 선언된 `osascript`가 처리한다.

## CLI (bin/)

`~/bin/`에 심링크하여 터미널 어디서든 사용할 수 있는 CLI 커맨드.

### claude-team

에이전트 팀을 즉시 생성하는 래퍼 스크립트. `--append-system-prompt`로 팀 생성을 강제하고, `--settings`로 `CLAUDE_CODE_ENABLE_TODO_TOOLS=1`을 넘겨 공유 작업 목록(Task 도구)을 켠다(Opus 5.5 등은 기본 꺼짐).

```bash
claude-team [team-type] ["작업 설명"]
```

| 팀 타입 | 구성 |
|---|---|
| `full` | 전체팀 (7명: PO + Designer + FE + BE + QA + OPS + DA) |
| `prod` | 프로덕션팀 (5명: PO + Designer + FE + BE + QA) |
| `dev` | 개발팀 (5명: FE + BE + QA + OPS + DA) |

```bash
# 개발팀 생성 + 작업 할당
claude-team dev "새로운 기능 개발"

# 프로덕션팀 생성 (작업 대기)
claude-team prod
```

설치:

```bash
ln -sf ~/Documents/FE/my-harness/bin/claude-team ~/bin/claude-team
```

## 동기화 (bin/harness-sync.mjs)

`~/.claude`가 원본이고, 이 저장소는 그중 공개할 파일만 담은 사본이다. 원본을 고친 뒤 이 스크립트로 사본이 따라가게 한다. 원본은 읽기만 하고 저장소에만 쓰며, 커밋·푸시는 하지 않는다. 의존성 없는 Node 스크립트다.

```bash
bin/harness-sync.mjs              # status: 어긋난 파일, 원본에만 있는 새 후보
bin/harness-sync.mjs sync         # 어긋난 추적 파일을 원본에서 복사 → 유출 검사 → 테스트
bin/harness-sync.mjs add <경로>    # 새 파일·디렉터리를 공개 대상에 추가
bin/harness-sync.mjs scan         # 저장소 전체 유출 검사
bin/harness-sync.mjs test         # 저장소의 *.test.mjs 실행
```

| 상태 | 뜻 | `sync`의 동작 |
|------|----|---------------|
| `stale` | 원본이 더 최신 | 복사 |
| `repo-newer` · `dirty` | 저장소에서 직접 고쳤거나 미커밋 변경이 있음 | 건너뜀 (`--force`로 덮어쓰기) |
| `gone` | 원본에 없음(삭제·이름 변경) | 그대로 둠 (`--prune`으로 삭제) |
| `keep` | 의도적으로 다름 (`settings.json`, `CLAUDE.md`) | 복사하지 않음 |
| `new?` | 원본에만 있고 추적되지 않음 | 복사하지 않음 — `add`로 추가하거나 private에 등록 |

옵션: `--dry-run`(쓰기 없이 계획만), `--no-test`, `--force`, `--prune`, `--verbose`(`scan`의 경고 상세).
환경변수: `CLAUDE_HOME`(원본, 기본 `~/.claude`), `HARNESS_REPO`(저장소, 기본 이 파일의 상위 폴더).

설정 파일은 둘이다.

- `bin/harness-sync.config.json` (추적): `keep`(의도적으로 다른 파일과 이유), `repoOnly`(저장소 전용 경로), `ignore`, `allow`(유출 검사 오탐을 `"경로#규칙"`으로 허용).
- `.harness-sync.local.json` (gitignore): `private`(공개하지 않을 원본 경로), `leakTerms`(올리면 안 되는 단어). 비공개 정보라 저장소에 두지 않는다.

유출 검사는 복사 전에 원본 파일에 돌며, 차단 건이 하나라도 있으면 아무것도 복사하지 않는다. 매칭된 값은 출력하지 않고 `파일:줄 규칙`만 보고한다. 보조 수단이며 완전한 검사가 아니다.

## 도구 (tools/)

### playwright-runner

`/qa-check acceptance`의 배치 모드와 style의 배치 측정(`skills/qa-check/scripts/measure-styles.mjs`)이 쓰는 Playwright 러너. 프로젝트에 아무것도 설치하지 않고, 리포트 폴더(`.orchestrator/qa/`)에 쓴 임시 spec을 한 번에 실행한다. 러너가 없으면 acceptance는 단계 모드(Playwright MCP)로 돈다.

`~/.claude/tools/playwright-runner/`에 이 디렉터리를 두고(복사 또는 심링크) 설치한다.

```bash
cd ~/.claude/tools/playwright-runner
npm install
npx playwright install chromium
```

브라우저는 Playwright 기본 캐시(macOS는 `~/Library/Caches/ms-playwright/`)를 쓰고, 같은 리비전이 이미 있으면 다시 받지 않는다. spec·config 템플릿은 `skills/qa-check/assets/`에 있다.

## 사용법

**메인 세션 (권장)**

```bash
claude
```

기본 Claude에 메인 세션 규칙(`output-styles/team-lead.md`)이 더해져 열린다. 대부분의 작업에 이걸 쓰면 된다.

**플래너**

```bash
claude --agent planner --settings '{"outputStyle":"default"}'
```

구현 없이 작업 계획만 수립한다. 복잡한 태스크의 설계/분석 단계에서 사용. `--settings`는 메인 세션 규칙이 에이전트에 섞이지 않게 끈다.

**에이전트 팀**

```bash
claude-team dev "작업 설명"
```

도메인 전문가 에이전트들을 팀으로 구성하여 협업. 자세한 내용은 위의 [CLI (bin/)](#cli-bin) 참조.

## 환경 변수

원격 훅 스크립트(`hooks/claude-remote-*.sh`)는 `CLAUDE_REMOTE_API_KEY`로 Claude Remote 서버에 인증한다. 값이 없으면 요청을 보내지 않고 끝난다. 키는 저장소에 커밋하지 않는다.

```bash
export CLAUDE_REMOTE_API_KEY="your-actual-api-key"
```

셸 프로필(`~/.zshrc` 등)에 추가하면 영구 적용된다.
