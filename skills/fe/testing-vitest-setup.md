# Vitest 설정 가이드

React + Next.js 프로젝트의 Vitest 설정 가이드. 예시는 Vitest 5·MSW 3에서 실행해 확인했다.

> Vitest 5부터 `vite`가 peer dependency이고, `clearMocks` 기본값이 `true`라 호출 기록은 테스트마다 지워지지만 구현은 남는다. `vi.mock`·`vi.hoisted`를 함수나 `describe`·`it` 안에서 부르면 에러가 난다(파일 최상위에서만 호출). — [Vitest 5 이행 가이드](https://vitest.dev/guide/migration)

***

## 목차

1. [설치](#설치)
2. [vitest.config.ts](#vitestconfigts)
3. [vitest.setup.ts](#vitestsetupts) — MSW, next/navigation, DOM Mock
4. [Coverage 설정](#coverage-설정)
5. [스크립트 설정](#스크립트-설정)
6. [디렉토리 구조](#디렉토리-구조)
7. [성능 최적화](#성능-최적화)

***

## 설치

```bash
pnpm add -D vitest vite @vitejs/plugin-react jsdom msw \
  @testing-library/react @testing-library/dom @testing-library/jest-dom @testing-library/user-event \
  @vitest/coverage-v8 @vitest/ui
```

> `@testing-library/jest-dom`은 메이저마다 지원하는 Vitest가 다르다. 기존 프로젝트에 추가할 때는 `npm view @testing-library/jest-dom peerDependencies`로 맞는 버전을 고른다.

***

## vitest.config.ts

```tsx
/// <reference types="vitest/config" />
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig({
  plugins: [react()],
  test: {
    // 환경 설정
    environment: 'jsdom',

    // 셋업 파일
    setupFiles: ['./vitest.setup.ts'],

    // 글로벌 API (describe, it, expect를 import 없이 사용)
    globals: true,

    // 테스트 파일 패턴
    include: ['src/**/*.test.{ts,tsx}'],
    exclude: ['node_modules', 'e2e/**'],

    // CSS 처리 (CSS modules는 클래스 이름을 그대로 돌려주는 proxy가 된다)
    css: {
      modules: { classNameStrategy: 'non-scoped' },
    },

    // 타임아웃
    testTimeout: 10000,

    // Alias 설정 (tsconfig paths와 일치시킴)
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
      '@/test-utils': path.resolve(import.meta.dirname, './src/test-utils'),
    },

    // `vi.stubGlobal`을 각 테스트 **전에** 자동 원복 — 테스트 간 mock 누설 방지.
    // IntersectionObserver/matchMedia 등을 테스트별로 오버라이드할 때 필수.
    // 수동 원복 대안: `afterEach(() => vi.unstubAllGlobals())`
    unstubGlobals: true,
  },
});
```

***

## vitest.setup.ts

```tsx
import '@testing-library/jest-dom/vitest';
import { afterEach, beforeAll, afterAll, expect, vi } from 'vitest';
import { server } from './src/mocks/server';

// --- MSW ---
// `onUnhandledFrame: 'error'`만으로는 부족하다. 요청이 네트워크 오류로 끝날 뿐이라, 컴포넌트가 그 오류를
// 처리하면 테스트가 통과한다. 핸들러 없는 요청을 모아 테스트를 실패시킨다
const unhandledRequests: string[] = [];
server.events.on('request:unhandled', ({ request }) => {
  unhandledRequests.push(`${request.method} ${request.url}`);
});
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
afterEach(() => {
  server.resetHandlers();
  expect(unhandledRequests.splice(0), 'MSW 핸들러가 없는 요청').toEqual([]);
});
afterAll(() => server.close());

// RTL cleanup은 `globals: true`라서 RTL이 afterEach에 자동 등록한다. 직접 호출하지 않는다.

// --- next/navigation Mock ---
vi.mock('next/navigation', async () => {
  const actual = await vi.importActual<typeof import('next/navigation')>('next/navigation');
  // 실제 훅처럼 매번 같은 참조를 돌려준다. 호출마다 새 객체를 만들면 이를 의존성으로 둔 effect가 렌더마다 다시 돈다
  const router = {
    push: vi.fn(),
    replace: vi.fn(),
    back: vi.fn(),
    forward: vi.fn(),
    refresh: vi.fn(),
    prefetch: vi.fn(),
  };
  const searchParams = new actual.ReadonlyURLSearchParams();
  const params = {};

  return {
    ...actual,
    useRouter: vi.fn(() => router),
    usePathname: vi.fn(() => '/'),
    useSearchParams: vi.fn(() => searchParams),
    useParams: vi.fn(() => params),
    // 실제 구현이 예외를 던져 실행을 멈춘다. 빈 함수로 두면 다음 줄이 계속 실행된다
    redirect: vi.fn(actual.redirect),
    notFound: vi.fn(actual.notFound),
  };
});

// --- window.matchMedia Mock ---
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })),
});

// --- ResizeObserver / IntersectionObserver Mock ---
// `new`로 호출되는 mock은 class나 function이어야 한다. Vitest 4부터 화살표 함수 구현
// (`vi.fn().mockImplementation(() => ({...}))`)을 `new`로 부르면 "is not a constructor"로 실패한다.
// 출처: https://v4.vitest.dev/guide/migration
class ObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() { return []; }
}
globalThis.ResizeObserver = ObserverStub as unknown as typeof ResizeObserver;
globalThis.IntersectionObserver = ObserverStub as unknown as typeof IntersectionObserver;

// --- scrollTo Mock ---
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
```

### 전역 Mock의 역할 구분

위의 `next/navigation`, `matchMedia`, `ResizeObserver`,
`IntersectionObserver`, `scrollTo`는 모두 **no-op 전역 stub**이다. 목적은 단 하나 —
jsdom에 없거나 Next.js 런타임에서만 존재하는 API를 참조하는 컴포넌트가
**import/렌더 시점에 터지지 않게** 하는 것이다. 테스트의 기대값을 검증하는 용도가 아니다.

예외는 `redirect`·`notFound`다. 실제처럼 예외를 던지므로 렌더 중에 호출되면 `render`가 던진다.
`expect(() => render(<Page />)).toThrow('NEXT_REDIRECT')`로 검증하고, `notFound`는 `'NEXT_HTTP_ERROR_FALLBACK;404'`로 확인한다.
async 함수(Server Action 등)에서는 `await expect(action()).rejects.toThrow('NEXT_REDIRECT')`로 쓴다.
— [redirect](https://nextjs.org/docs/app/api-reference/functions/redirect), [notFound](https://nextjs.org/docs/app/api-reference/functions/not-found)

행동을 트리거해야 하는 테스트(예: 스크롤 진입 시 다음 페이지 로드, 뷰포트 변경 시 레이아웃 분기)는
이 no-op을 **테스트 파일 내에서 `vi.stubGlobal`로 오버라이드**한다:

```tsx
// beforeEach나 it 안에서 호출한다. unstubGlobals가 각 테스트 전에 원복하므로 파일 최상위에서 부르면 사라진다
type ObserverCallback = (entries: Pick<IntersectionObserverEntry, 'isIntersecting'>[]) => void;
const mockIntersectionObserver = vi.fn(function (_callback: ObserverCallback) {
  return { observe: vi.fn(), unobserve: vi.fn(), disconnect: vi.fn() };
});
vi.stubGlobal('IntersectionObserver', mockIntersectionObserver);

// 이후 mockIntersectionObserver.mock.calls[0][0]을 통해
// observer 콜백을 수동으로 호출해 "뷰포트 진입" 이벤트를 시뮬레이션
```

**원복은 자동이 안전하다**. 위 `vitest.config.ts`에 `unstubGlobals: true`를 켜두면 Vitest가
각 테스트 전에 `vi.unstubAllGlobals()`를 호출한다. 이 옵션이 없으면 한 테스트의 stub이
다음 테스트에 누설되어 "왜 observe가 두 번 불리지?" 같은 디버깅 지옥에 빠진다.
수동 대안: `afterEach(() => vi.unstubAllGlobals())`.
`unstubGlobals`는 `vi.stubGlobal`만 되돌린다. `mockReturnValue`로 바꾼 `next/navigation` mock은 `mockReset()`으로 원복한다(`testing-nextjs.md` §테스트별 오버라이드).

출처: Vitest `vi.stubGlobal` — https://vitest.dev/api/vi.html#vi-stubglobal

***

## Coverage 설정

```tsx
// vitest.config.ts 내 test 설정에 추가
{
  coverage: {
    provider: 'v8',
    reporter: ['text', 'html', 'lcov'],
    include: ['src/**/*.{ts,tsx}'],
    exclude: [
      'src/**/*.test.{ts,tsx}',
      'src/**/*.stories.{ts,tsx}',
      'src/test-utils.tsx',
      'src/test/**',
      'src/mocks/**',
      'src/types/**',
      'src/**/*.d.ts',
    ],
    // 못 미치면 실행이 실패한다(exit 1). 전체 수치 대신 핵심 로직 폴더에만 건다 (testing.md §3.5)
    thresholds: {
      'src/features/checkout/lib/**': { branches: 90, functions: 90 }, // 경로는 프로젝트의 핵심 로직으로 바꾼다
    },
  },
}
```

실행:

```bash
pnpm vitest run --coverage
```

***

## 스크립트 설정

```json
// package.json
{
  "scripts": {
    "test": "vitest",
    "test:run": "vitest run",
    "test:coverage": "vitest run --coverage",
    "test:ui": "vitest --ui",
    "test:watch": "vitest --watch",
    "test:e2e": "playwright test",
    "test:e2e:ui": "playwright test --ui"
  }
}
```

| 명령어 | 용도 |
|--------|------|
| `pnpm test` | watch 모드로 실행 (개발 중) |
| `pnpm test:run` | 한 번 실행 (CI) |
| `pnpm test:coverage` | 커버리지 리포트 생성 |
| `pnpm test:ui` | Vitest UI 대시보드 |
| `pnpm test:e2e` | Playwright E2E 실행 |

***

## 디렉토리 구조

```
project/
├── vitest.config.ts         ← Vitest 설정
├── vitest.setup.ts          ← 글로벌 셋업 (MSW, Mock, RTL)
├── playwright.config.ts     ← Playwright 설정
├── src/
│   ├── test-utils.tsx       ← Custom render + re-exports
│   ├── test/
│   │   └── factories.ts    ← Test data factory 함수들
│   ├── mocks/
│   │   ├── server.ts       ← MSW setupServer
│   │   └── handlers.ts     ← 핸들러 루트 (feature 핸들러를 모음)
│   ├── features/
│   │   └── users/
│   │       ├── api/
│   │       │   └── handlers.ts  ← Feature별 MSW 핸들러
│   │       ├── components/
│   │       │   ├── UserList.tsx
│   │       │   └── UserList.test.tsx
│   │       └── hooks/
│   │           ├── useUsers.ts
│   │           └── useUsers.test.ts
│   └── utils/
│       ├── formatDate.ts
│       └── formatDate.test.ts
└── e2e/
    └── checkout.spec.ts     ← 사용자 여정마다 파일 하나 (testing-e2e.md)
```

***

## 성능 최적화

### 1. 테스트 격리: `pool`

기본값이 `forks`라 따로 설정하지 않는다. `threads`가 더 빠르지만 `process.chdir()`·네이티브 모듈에서 문제가 생길 수 있다. — [pool](https://vitest.dev/config/pool)

### 2. 타입 체크 분리

Vitest에서 타입 체크를 하지 않고, `tsc --noEmit`으로 별도 실행.

```bash
# CI에서
pnpm tsc --noEmit && pnpm vitest run
```

### 3. 병렬 실행

```tsx
test: {
  // 파일 수준 병렬 (기본 활성)
  fileParallelism: true,
  // 테스트 수준 병렬은 비활성 권장 (RTL cleanup 충돌)
  sequence: { concurrent: false },
}
```

***

> 관련: [testing.md](testing.md)
