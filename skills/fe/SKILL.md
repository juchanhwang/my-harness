---
name: fe
description: >
  Use when working on React/Next.js/TypeScript frontend code —
  .tsx/.jsx/.ts/.css 파일 작성·수정·리뷰, 컴포넌트/훅/상태관리(Zustand,
  TanStack Query)/폼/성능 최적화/접근성/테스트(Vitest, MSW, Playwright,
  속성 기반 테스트 fast-check)/
  Server Actions/라우팅/리팩토링/코드 리뷰가 필요한 상황. 사용자가 명시적으로
  '프론트엔드'라고 말하지 않더라도 .tsx/.jsx 파일이 등장하거나 React/Next.js
  키워드(컴포넌트, 훅, 스타일링, 번들 최적화, React 패턴, UI 테스트 등)가
  나오면 반드시 활성화한다.
---

# FE Domain Knowledge

매핑 테이블의 참조 파일에는 여러 프로젝트에 공통으로 쓰는 패턴과 안티패턴이 담겨 있다.
프로젝트의 CLAUDE.md나 기존 코드와 다르면 프로젝트를 따른다.
코드를 작성하거나 리뷰하기 전에 아래 매핑 테이블에서 태스크에 해당하는 파일을 반드시 Read하라.

**기본 경로**: `~/.claude/skills/fe/` — 아래 테이블의 파일명 앞에 이 경로를 붙여서 Read한다.

> 📎 **Next.js 공식 API 레퍼런스는 `vendor/vercel/`에 있다. 필요할 때 Read한다.** FE 스킬 본문은 **공통 패턴과 선택 기준**(nuqs URL state, `ActionResult<T>` 타입, Toss TDS 패턴 등)을 다룬다.
>
> | 주제 | 참고 문서 |
> |---|---|
> | App Router 기본, 라우팅/레이아웃, `loading.tsx`/`error.tsx`/`not-found.tsx`, 네비게이션(`useRouter`, `Link`, `redirect`), Metadata API | `vendor/vercel/nextjs/index.md` + `references/file-conventions.md`·`functions.md`·`error-handling.md`·`metadata.md` |
> | Server Actions 기본 동작, `'use server'`, `useActionState`, `useOptimistic`, `revalidatePath`/`revalidateTag` | `vendor/vercel/nextjs/index.md` + `references/directives.md`·`data-patterns.md` |
> | Cache Components, `'use cache'`, `cacheLife`, `cacheTag`, `updateTag`, PPR, `unstable_cache` 마이그레이션 | `vendor/vercel/next-cache-components/index.md` |
> | 미들웨어/`proxy.ts`(Next.js 16 rename), 요청 가로채기 | `architecture.md` §3.3 `proxy.ts` 항목 + `security.md` §proxy.ts 런타임. 그 밖은 context7(`/vercel/next.js`)로 조회 |
> | Turbopack 설정/디버깅 | `build-optimization.md` §3.4 (설정) · §3.1 (번들 분석). 그 밖은 context7(`/vercel/next.js`)로 조회 |
> | shadcn/ui CLI, 컴포넌트 설치/테마 | context7으로 shadcn/ui 공식 문서 조회 |
> | React 렌더링 성능·Effect | `performance-react-rendering.md` + `react-effects.md`. waterfall·번들 규칙은 `vercel-react-best-practices` 스킬(설치돼 있을 때) |
>
> **설치된 Next.js에 공식 문서가 들어 있으면 그것을 우선한다.** `node_modules/next/dist/docs/`(16.2 이상)에 설치된 버전과 맞는 문서가 있고, `llms.txt`에서 주제를 검색한다. 모노레포는 `next`를 의존하는 앱 폴더에서 찾는다. 없으면 context7(`/vercel/next.js`)로 조회한다. vendor 문서는 복사해 둔 스냅샷이라 이들과 다르면 공식 문서를 따른다.
>
> `⚡` 표시된 태스크 행은 로컬 vendor 문서(`vendor/vercel/`)를 필요 시 Read한다. FE 고유 보조 파일은 항상 Read한다.

## 핵심 원칙
- 코드 철학: "변경하기 쉬운 코드 = 좋은 코드"
- **코드 품질 4대 원칙** (code-quality.md): 가독성, 예측가능성, 응집도, 결합도
- **아키텍처 5 기본 원칙** (architecture.md §1): Colocation · AHA · 단방향 의존성 · Server-First · SRP

## 기술 스택

**버전**: 새 프로젝트는 최신 안정판을 쓰고 `npm view <패키지> version`으로 확인한다. 기존 프로젝트는 설치된 버전을 따른다. 문서의 "v5부터" 같은 표기는 그 버전에서 방법이 바뀌었다는 뜻이지, 그 버전을 쓰라는 뜻이 아니다. 예시가 설치된 버전과 맞지 않으면 그 버전의 공식 문서를 우선한다.

**라이브러리**: 아래 목록은 추천이지 기본 설치 목록이 아니다. 프로젝트에 이미 있는 것을 쓴다. 프로젝트에 없고 사용자가 정하지 않은 라이브러리는 넣지 말고, 필요한 이유와 함께 먼저 제안한다.

* **Language**: TypeScript (strict mode)
* **Framework**: React latest, Next.js (App Router)
* **상태 관리**: Zustand (클라이언트), TanStack Query (서버 상태)
* **스키마 검증**: Zod — 문자열 포맷은 `z.email()`·`z.url()`·`z.uuid()`, 필드 에러는 `z.flattenError(err).fieldErrors`. v3식 `z.string().email()`·`err.flatten()`은 deprecated
* **디자인 시스템**: TDS (Toss Design System) 패턴, shadcn/ui
* **유틸리티**: es-toolkit, overlay-kit, es-hangul
* **빌드**: Turborepo, pnpm
* **테스트**: Vitest, Playwright

## 태스크-지식 매핑

| 태스크 유형 | 판단 기준 | Read할 파일 |
|---|---|---|
| 컴포넌트 작성/수정 | UI 구조·분리·합성이 핵심 | `code-quality.md` + `component-patterns.md` + `react-effects.md` + `design-system.md` + `testing.md` |
| API 연동/데이터 패칭 | fetch·mutation·캐싱이 핵심 | `async-patterns.md` + `state-management.md` + `error-handling.md` + `testing.md` |
| 상태 관리 설계 | 상태 위치(서버/URL/전역/로컬) 결정 | `state-management.md` + `state-colocation.md` + `react-effects.md` |
| 프로젝트 구조/설계 | 디렉토리·모듈 경계·레이어 분리 | `architecture.md` + `code-quality.md` |
| 테스트 작성 (기본) | 유틸·훅·로직 단위 테스트 | `testing.md` + `testing-vitest-setup.md` + `testing-msw.md` |
| 테스트 작성 (컴포넌트) | 컴포넌트 렌더링·인터랙션 테스트 | `testing.md` + `testing-component-patterns.md` |
| 테스트 작성 (Next.js) | RSC·라우트 핸들러·미들웨어 테스트 | `testing.md` + `testing-nextjs.md` |
| 테스트 작성 (속성 기반) | 금액·할인·기간 계산, 파싱·직렬화·정렬·reducer·비동기 응답 순서처럼 "어떤 입력이든 지키는 규칙"이 있는 로직, fast-check·뮤테이션 테스트 | `testing.md` + `testing-property-based.md` |
| 테스트 작성 (E2E) | 브라우저로 확인하는 사용자 여정, Playwright, 플레이키 | `testing.md` + `testing-e2e.md` |
| 성능 이슈 — SSR/streaming | Next.js SSR 런타임, `'use client'` 경계, streaming, push-down 패턴 | `performance-ssr.md` + `monitoring.md` |
| 성능 이슈 — React 렌더링 | Compiler, memo/useMemo/useCallback, 가상화, 1ms 룰 | `performance-react-rendering.md` + `monitoring.md` |
| 성능 이슈 — 빌드/번들 | tree-shaking, 코드 스플리팅, `optimizePackageImports`, Turborepo 캐시 | `build-optimization.md` + `ci-cd.md` |
| 이미지/폰트 최적화 | `next/image`·`next/font`·CLS·LCP 방어 | ⚡ `vendor/vercel/nextjs/references/image.md`·`font.md` + `next-assets.md` |
| 접근성 관련 | 스크린리더·키보드·ARIA·시맨틱 HTML | `accessibility.md` |
| 디자인 시스템/UI | 공통 UI 컴포넌트·토큰·테마 | `design-system.md` + `component-patterns.md` + `styling.md` |
| Figma 시안 기반 화면 작업 | 브리프·계획에 Figma 노드 링크가 있다(새로 만들기·다시 그리기·수정) | `figma.md` + `design-system.md` + `accessibility.md` |
| 폼 구현 | 사용자 입력 수집·유효성 검증·제출 | `forms.md` + `component-patterns.md` + `error-handling.md` + `accessibility.md` + `testing.md` |
| 에러 처리 | Error Boundary·에러 UI·로깅 | `error-handling.md` |
| 라우팅/네비게이션 | URL 구조·페이지 전환·동적 라우트 | ⚡ `vendor/vercel/nextjs/references/file-conventions.md`·`functions.md` + `state-management.md` §4 URL 상태 (nuqs) |
| 유틸리티/라이브러리 선택 | 외부 패키지 도입·교체 판단 | `libraries.md` |
| TypeScript 설계 | 타입 정의·제네릭·유틸 타입 | `typescript.md` + `code-quality.md` |
| 국제화(i18n) | 다국어·번역 키·로케일 | `i18n.md` |
| SEO | 메타태그·OG·구조화 데이터 | `seo.md` |
| 보안 | XSS·CSRF·인증 토큰 처리 | `security.md` |
| CI/CD/배포 | 빌드 파이프라인·배포 설정 | `ci-cd.md` + `git-workflow.md` |
| 모니터링/분석 | 에러 추적·사용자 행동 수집 | `monitoring.md` + `analytics.md` |
| Server Actions | 서버 mutation·form action·revalidation | ⚡ `vendor/vercel/nextjs/references/directives.md`·`data-patterns.md` + `forms.md` §5 (ActionResult 타입 + Zod + 권한 검증) + `error-handling.md` + `testing.md` |
| 리팩토링 | 기존 코드 구조 개선 (기능 변경 없음) | `react-effects.md` + `code-quality.md` + `component-patterns.md` + `architecture.md` + `state-management.md` |
| 코드 리뷰 | PR·코드 품질 검토 | `code-review.md` + `code-quality.md` + `react-effects.md` + `accessibility.md` + 리뷰 대상에 따라 관련 파일 추가 참조 |
| 버그 수정/디버깅 | 재현·원인 추적·수정·재발 방지 | `debugging.md` + `error-handling.md` + `react-effects.md` + 버그 영역에 따라 관련 파일 추가 참조 |

**복합 태스크**: 여러 유형에 해당하면 관련 행의 파일을 합집합으로 읽는다.
- 새 페이지 개발 → architecture.md + code-quality.md + design-system.md + async-patterns.md + testing.md
- API 연동 폼 → async-patterns.md + forms.md + error-handling.md + testing.md

**테스트 파일 선택 가이드**: testing.md는 항상 읽고, 나머지 테스트 파일은 태스크에 맞게 선택적으로 읽는다. 기능 구현·버그 수정에 계산 규칙이 있으면 `testing-property-based.md`도 읽는다.
