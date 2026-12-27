# Testing Guide

> "테스트가 소프트웨어가 사용되는 방식과 닮을수록, 테스트를 더 신뢰할 수 있다." — Kent C. Dodds

## 목차

- [서브파일 라우팅](#서브파일-라우팅) — 작업별로 읽을 테스트 문서
- [1. 핵심 철학](#1-핵심-철학) — 4대 원칙
- [2. 레이어 비중 — Testing Trophy](#2-레이어-비중--testing-trophy)
- [3. 무엇을 테스트할 것인가](#3-무엇을-테스트할-것인가) — Use case + Risk, 코드 유형별, 회색지대, 커버리지
- [4. 추천 스택](#4-추천-스택)
- [5. 작성 절차](#5-작성-절차)
- [6. RTL 베스트 프랙티스](#6-rtl-베스트-프랙티스) — 쿼리 우선순위, `userEvent`, `findBy`, Custom Render
- [7. 테스트 구조 컨벤션](#7-테스트-구조-컨벤션)
- [8. 금지 사항](#8-금지-사항)

***

## 서브파일 라우팅

이 파일은 FE 테스트 철학/원칙의 hub다. 구체 구현은 아래 서브파일을 참조한다.

| 상황 | Read할 서브파일 |
|---|---|
| Vitest 초기 설정, setup 파일, 전역 모킹 | `testing-vitest-setup.md` |
| 컴포넌트 렌더링/인터랙션/Custom Render | `testing-component-patterns.md` |
| API 모킹, MSW 핸들러, 에러/지연/인증 시나리오 | `testing-msw.md` |
| Next.js App Router (RSC, Route Handler, Server Actions, middleware) | `testing-nextjs.md` |
| 규칙으로 말할 수 있는 순수 로직(파싱·직렬화·정렬·reducer), fast-check, 뮤테이션 테스트 | `testing-property-based.md` |

***

## 1. 핵심 철학

**검증은 코드의 공개 인터페이스로만 한다.** 코드의 사용자는 둘이다 — 화면을 보고 조작하는
최종 사용자, 코드를 가져다 쓰는 개발자. 테스트는 이 둘이 닿는 곳만 쓴다.

| 대상 | 공개 인터페이스 (검증 O) | 구현 세부사항 (검증 X) |
|---|---|---|
| 컴포넌트 | 렌더 결과(role·텍스트·접근성 상태 `disabled`·`checked`·`expanded`), props와 props 콜백(`onSubmit` 호출 인자) | 내부 state, state setter, 내부 핸들러·내부 훅, 자식 컴포넌트 이름 |
| 훅 | 인자, 반환값 | 내부 `useState`·`useRef` 값 |
| 함수 | 입력, 출력 | 내부 헬퍼 호출 여부 |
| 경계 | 라우터 이동(`push`), 네트워크 요청, `revalidatePath` 호출 | — |

구현 세부사항을 검증하는 테스트는 두 방향으로 틀린다
([Kent C. Dodds, Testing Implementation Details](https://kentcdodds.com/blog/testing-implementation-details)):

- **False negative** — 동작이 같은 리팩토링(state 이름 변경, class→hooks)에도 깨진다.
- **False positive** — 내부 메서드를 직접 호출하므로, 이벤트 연결이 끊겨 실제로 고장 나도 통과한다.

```tsx
// ❌ BAD: 컴포넌트 내부 훅을 모킹하고 호출 여부만 확인한다
//   - 모달 렌더링이 깨져도 통과한다 (false positive)
//   - open을 show로 바꾸는 리팩토링에 깨진다 (false negative)
vi.mock('./useModal', () => ({ useModal: () => ({ isOpen: false, open: openMock }) }));
await user.click(screen.getByRole('button', { name: '로그인' }));
expect(openMock).toHaveBeenCalled();

// ✅ GOOD: 사용자가 클릭하고, 사용자가 보는 결과를 확인한다
await user.click(screen.getByRole('button', { name: '로그인' }));
expect(screen.getByRole('dialog', { name: '로그인' })).toBeInTheDocument();
```

### 4대 원칙

1. **공개 인터페이스만 검증** — 위 표의 오른쪽 열은 검증하지 않는다.
2. **사용자 관점 상호작용** — 클릭, 타이핑, 화면에 나타난 결과 확인으로 테스트를 작성한다.
3. **접근성 기반 쿼리** — DOM의 id/class 대신 role, label, 보이는 텍스트로 요소를 찾는다 (§6).
4. **모킹 최소화** — 네트워크/브라우저 API/프레임워크 경계만 모킹. 나머지는 실제 컴포넌트와 훅을 렌더링한다.

***

## 2. 레이어 비중 — Testing Trophy

> "Write tests. Not too many. Mostly integration." — Guillermo Rauch (Kent C. Dodds의 글에서 인용)
> (https://kentcdodds.com/blog/write-tests)

Pyramid가 아닌 Trophy를 따른다. 신뢰도 대비 비용이 가장 좋은 **통합 테스트**(컴포넌트 + 훅 + MSW)에
가장 많이 쓴다. Unit은 분기가 많은 순수 로직에, E2E는 크리티컬 패스에 한정한다.
가장 아래층은 정적 분석(TypeScript, ESLint)이다. 타입과 lint가 잡는 오류는 테스트로 다시 검증하지 않는다.
레이어별 도구는 §4.

***

## 3. 무엇을 테스트할 것인가

모든 코드에 테스트를 쓰지 않는다. 비용(작성 + 유지보수)이 이익(회귀 방지 · 문서화 ·
리팩토링 안전망)을 넘으면 쓰지 않는다. 아래 3층을 **위에서 아래로** 적용하고, 답이 나오면 멈춘다.

### 3.1 1차 기준 — Use case + Risk

1. 주요 사용자 시나리오를 리스트업한다 — "로그인한다", "장바구니에 담는다", "결제를 완료한다".
2. 각 use case에 **영향도**(깨지면 얼마나 아픈가: 매출 중단·데이터 손실 > UI 글리치)와
   **빈도**(얼마나 자주 쓰이는가)를 매긴다.
3. `영향도 × 빈도` 상위부터 테스트를 작성한다. 한 use case가 컴포넌트·훅·API를 관통하므로
   자연히 통합 테스트 중심이 된다.

> 출처: Kent C. Dodds, "How to know what to test" — https://kentcdodds.com/blog/how-to-know-what-to-test

### 3.2 2차 보조 — 코드 유형별 카탈로그

use case 접근이 닿지 않는 코드(공용 유틸, 디자인 시스템 컴포넌트, 외부 계약 경계 등)는
아래 카탈로그로 판단한다.

#### 반드시 쓴다 (Must)

| 유형 | 이유 |
|---|---|
| **분기·경계 조건이 있는 순수 함수** — 포맷터, 파서, 계산 로직, 유효성 검증 | 입력/출력이 명확해 작성 비용이 가장 낮다 |
| **복잡한 상태를 가진 커스텀 훅** — `useAuth`, `useDebounce`, reducer 훅 | 상태 전이를 수동으로 검증 불가 |
| **상태·분기·상호작용이 있는 공통 UI** — Modal(open/close), Form(validation), Combobox, Tabs | 한 번 작성해 수백 곳 보호. 무상태 Button 같은 단순 래퍼는 Don't 범주 |
| **크리티컬 패스** — 로그인, 결제, 가입 | 장애 시 매출·신뢰 직결 |
| **버그 수정** — 실제 발견된 버그 지점 | 같은 버그를 두 번 겪지 않는다 (regression) |
| **외부 계약 경계** — API 클라이언트, Server Action, Route Handler의 입출력 스키마 | 계약 위반이 가장 비싼 버그 |

#### 쓰지 않는다 (Don't)

| 유형 | 이유 |
|---|---|
| **순수 JSX 배치 컴포넌트** — `<h1>{title}</h1>` 수준 | 테스트 = JSX 재작성, 타입체커가 이미 커버 |
| **단순 래퍼** — `const Card = (p) => <div {...p} />` | 동일 이유 |
| **스타일링 · 애니메이션** | RTL로 CSS 검증 불가. Visual regression(Storybook + Chromatic) 영역 |
| **프레임워크 기본 동작** — `next/link`가 `<a>`로 렌더되는지 | 프레임워크를 테스트하는 셈 |
| **Third-party 라이브러리 내부 동작** | 책임 영역 밖 |
| **한 번 쓰고 버릴 코드** — 일회성 마이그레이션, 수명 짧은 실험 | 비용 > 이익 |
| **async Server Component 자체 렌더링** | Vitest가 지원하지 않는다 → 로직 추출 후 Unit, 나머지는 E2E (`testing-nextjs.md` §Server Component) |

> Must의 순수 함수·reducer 중 "어떤 입력이든 지키는 규칙"(왕복, 불변식, 멱등)이 있는 것은 예시 테스트에
> 속성 기반 테스트를 더한다. 속성은 예시를 대체하지 않는다 — 판단 기준은 `testing-property-based.md` §1.

> Don't의 단순 컴포넌트는 검증하지 않는다는 뜻이 아니다. 별도 테스트를 쓰지 않을 뿐,
> **부모의 통합 테스트에 자연히 포함된다.**

### 3.3 회색지대 체크리스트 (팀 휴리스틱)

3.1·3.2로 판단이 서지 않을 때만 쓴다. **2개 이상 YES면 작성**한다.

1. 깨지면 사용자가 눈치채는가? (즉시 UI가 아니라 언젠가 데이터로 드러나도 YES)
2. 변경 빈도가 높거나 불변식이 엄격한가?
3. 동작의 복잡도가 주석·타입으로 표현하기 어려운가?

### 3.4 커버리지 숫자에 대한 주의

`testing-vitest-setup.md`의 threshold 70%는 **강제 커트라인이 아닌 경고선**이다.
크리티컬 패스·도메인 로직은 90~100%, 포장지 컴포넌트는 0%여도 무방하다.
"전체 N%" 달성을 위해 Must가 아닌 코드까지 테스트를 채우는 건 안티패턴이다.

***

## 4. 추천 스택

| 레이어 | 도구 | 대상 |
|--------|------|------|
| **Unit** | Vitest | 순수 함수, 유틸리티, 포맷터 |
| **Property** | Vitest + fast-check (`@fast-check/vitest`) | 순수 로직의 규칙 — 왕복·불변식·액션 시퀀스 |
| **Component/Integration** | Vitest + RTL + MSW | Client Component, 폼, UI 상호작용, 훅 |
| **E2E** | Playwright | RSC, 라우팅, 결제/인증 등 크리티컬 패스 |
| **Visual** | Storybook + Chromatic | 디자인 시스템 컴포넌트 회귀 |

***

## 5. 작성 절차

대상을 정했으면(§3) 코드를 쓰기 전에 사람이 손으로 확인하는 절차부터 적는다. 단언을
구현 코드를 보고 정하면 구현 세부사항으로 끌려간다.

1. **사용자를 적는다** — 최종 사용자, 이 코드를 가져다 쓰는 개발자(props·인자를 넘기는 쪽).
2. **사용자별 수동 확인 절차를 적는다** — Given(렌더·데이터) → When(사용자 행동) → Then(사용자가 보는 결과, props 콜백·경계 호출).
3. **그 절차를 그대로 코드로 옮긴다.** 절차에 없는 내부 값은 단언하지 않는다.

작성한 테스트는 두 질문으로 점검한다.

- 같은 동작을 다르게 구현해도(state 구조·이름 변경) 통과하는가? → 아니면 false negative 위험
- 이벤트 연결이나 핵심 로직을 끊으면 실패하는가? → 아니면 false positive 위험

***

## 6. RTL 베스트 프랙티스

### 쿼리 우선순위 (반드시 지킬 것)

```
1순위: getByRole('button', { name: '제출' })        ← 가장 권장
2순위: getByLabelText('이메일')                       ← 폼 요소
3순위: getByPlaceholderText('검색어를 입력하세요')      ← 대안
4순위: getByText('환영합니다')                         ← 보이는 텍스트
5순위: getByDisplayValue('test@example.com')         ← 폼 값
최하위: getByTestId('submit-btn')                     ← 최후의 수단
```

> `getByTestId`는 role이나 label로 접근할 수 없는 요소에 한정한다.
> 출처: https://testing-library.com/docs/queries/about#priority

### userEvent > fireEvent

```tsx
// ❌ BAD: 단일 DOM 이벤트만 발생
fireEvent.click(button);

// ✅ GOOD: pointer·focus·keyboard 이벤트 시퀀스 전체 시뮬레이션
const user = userEvent.setup();
await user.click(button);
```

`userEvent.setup()`을 테스트마다 한 번 호출하고 재사용한다. fake timers와 함께 쓰면
`vi.useFakeTimers({ shouldAdvanceTime: true })`로 켜고, `userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`로 넘긴다.
`advanceTimers`만으로는 `await user.type()`이 끝나지 않는다 (`testing-component-patterns.md` §Debounce/Throttle 테스트).

### 비동기 UI: findBy 사용

```tsx
// ❌ BAD: DOM 요소 대기를 waitFor로 감싸기
await waitFor(() => {
  expect(screen.getByText('로딩 완료')).toBeInTheDocument();
});

// ✅ GOOD: findBy가 내부적으로 polling
expect(await screen.findByText('로딩 완료')).toBeInTheDocument();
```

`waitFor`는 `findBy`로 표현할 수 없는 대기에 쓴다 — mock 호출 대기, `renderHook`의
`result.current` 상태 대기(DOM이 없음).

### Custom Render Wrapper

`customRender`, `AllProviders`, QueryClient 설정은 `testing-component-patterns.md` §Custom Render Setup 참조.

***

## 7. 테스트 구조 컨벤션

- **파일 위치**: Co-location — 테스트 파일은 소스 옆에 둔다(`LoginForm.tsx` ↔ `LoginForm.test.tsx`).
  전체 구조는 `testing-vitest-setup.md` §디렉토리 구조.
- **본문**: §5의 절차대로 `// Given` `// When` `// Then` 주석으로 나눈다.
- **`it` 설명**: 사용자 행동과 결과로 서술한다.

```tsx
// ❌ BAD: 구현 중심 서술
it('setIsOpen을 true로 설정한다')
it('handleSubmit을 호출한다')

// ✅ GOOD: 사용자 관점 서술
it('버튼을 클릭하면 모달이 열린다')
it('폼을 제출하면 성공 메시지가 표시된다')
it('잘못된 이메일을 입력하면 에러 메시지가 나타난다')
```

***

## 8. 금지 사항

| 패턴 | 이유 |
|------|------|
| `container.querySelector('.btn')` | CSS 선택자로 요소 검색 — 구현 종속 |
| `expect(setState).toHaveBeenCalled()`, 내부 핸들러 spy | 구현 세부사항 검증 (§1). props 콜백·경계 호출 검증은 허용 |
| userEvent로 표현할 수 있는 상호작용에 `fireEvent` 사용 | userEvent로 대체 (§6). userEvent가 지원하지 않는 이벤트에는 `fireEvent`를 쓴다 |
| Snapshot 남용 | 큰 스냅샷은 변경 시 무심코 update — 신뢰도 0 |
| `render`·`userEvent` 주변의 `act()` 수동 감싸기 | RTL이 이미 감싼다. 예외: `renderHook`의 `result.current` 함수 직접 호출, `vi.advanceTimersByTime` 등 RTL을 거치지 않는 상태 변경 |
| `vi.mock('../../components/Button')`, `vi.mock('./useModal')` | 자식 컴포넌트·내부 훅 모킹 — 통합 테스트의 의미 상실. `next/navigation` 같은 프레임워크 경계 모킹은 허용 |
| `cleanup()` 수동 호출 | `globals: true`면 RTL이 `afterEach`에 자동 등록 |
| 테스트 간 상태 공유 | 각 테스트는 독립적이어야 함 |

***

> 관련: [code-quality.md](code-quality.md) · [ci-cd.md](ci-cd.md) · [testing-vitest-setup.md](testing-vitest-setup.md) · [testing-msw.md](testing-msw.md) · [testing-component-patterns.md](testing-component-patterns.md) · [testing-nextjs.md](testing-nextjs.md) · [testing-property-based.md](testing-property-based.md)
