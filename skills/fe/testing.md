# Testing Guide

> "테스트가 소프트웨어가 사용되는 방식과 닮을수록, 테스트를 더 신뢰할 수 있다." — Kent C. Dodds

## 목차

- [서브파일 라우팅](#서브파일-라우팅) — 작업별로 읽을 테스트 문서
- [1. 핵심 철학](#1-핵심-철학) — 4대 원칙
- [2. 레이어 비중 — Testing Trophy](#2-레이어-비중--testing-trophy)
- [3. 무엇을 테스트할 것인가](#3-무엇을-테스트할-것인가) — Use case + Risk, 코드 유형별, 네 질문, 중복 없이 나누기, 커버리지
- [4. 추천 스택](#4-추천-스택)
- [5. 작성 절차 — 테스트를 먼저 쓴다](#5-작성-절차--테스트를-먼저-쓴다) — 작업별 순서, 여섯 단계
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
| 규칙으로 말할 수 있는 로직(금액·할인·기간 계산, 파싱·직렬화·정렬·reducer, 비동기 응답 순서), fast-check, 뮤테이션 테스트 | `testing-property-based.md` |
| 브라우저에서 사용자 여정을 확인하는 E2E(Playwright), 플레이키 처리 | `testing-e2e.md` |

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
리팩토링 안전망)을 넘으면 쓰지 않는다. 3.1과 3.2로 테스트할 대상을 고르고, **테스트 하나하나는 3.3의 네 질문을 통과해야 쓴다.**
「반드시 쓴다」에 해당하는 코드도 마찬가지다.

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
| **async Server Component 자체 렌더링** | Vitest가 지원하지 않는다 → 로직 추출 후 Unit, 나머지는 E2E (`testing-nextjs.md` §Server Component 테스트) |

> Must의 순수 함수·reducer 중 "어떤 입력이든 지키는 규칙"(왕복, 불변식, 멱등)이 있는 것은 예시 테스트에
> 속성 기반 테스트를 더한다. 속성은 예시를 대체하지 않는다 — 판단 기준은 `testing-property-based.md` §1.

> Don't의 단순 컴포넌트는 검증하지 않는다는 뜻이 아니다. 별도 테스트를 쓰지 않을 뿐,
> **부모의 통합 테스트에 자연히 포함된다.**

### 3.3 테스트마다 답할 네 질문

테스트를 더하거나 바꾸기 전에 테스트마다 답한다. 1이나 4가 아니면 쓰지 않는다. 2나 3을 채우지 못하면 테스트를 고쳐 쓰고, 고칠 수 없으면 뺀다.

1. **쓸 가치** — 입력에 따라 결과가 바뀌는 로직(분기·계산·변환·권한·저장)이 있고, 이 테스트가 다음 변경 때 실행되는가? 정적 마크업·CSS·문구·설정값은 로직이 아니다.
2. **잡는 고장** — 실패하면 사용자나 호출자가 무엇을 겪는지 한 문장으로 쓸 수 있고, 그 고장이 나면 실제로 실패하는가? 「속성이 빠진다」가 아니라 「동의 없이 다음 화면으로 넘어간다」처럼 쓴다. 핸들러를 직접 부르는 테스트는 버튼 연결이 끊겨도 통과하므로 여기서 걸린다.
3. **리팩터링 내성** — 동작이 같은 변경(마크업 구조, 클래스 이름, 함수 나누기)에도 통과하는가?
4. **새로 잡는 고장** — 이 테스트를 지우면 아무 테스트도 잡지 못하게 되는 고장이 있는가? 없으면 중복이다. 나누는 방법은 §3.4.

작업을 마치면 더하거나 바꾼 테스트마다 2와 3의 답을 한 줄씩 보고한다. 한 줄로 쓰지 못하는 테스트는 뺀다.
로직이 없는 변경에는 테스트를 더하지 않고, 무엇으로 확인했는지(화면 확인, 기존 테스트 통과)를 적는다.

> 출처: Kent Beck, [Test Desiderata](https://testdesiderata.com/) · Kent C. Dodds, [Testing Implementation Details](https://kentcdodds.com/blog/testing-implementation-details)

### 3.4 같은 고장은 한 곳에서만 검사한다

| 검사할 것 | 검사하는 곳 |
|---|---|
| 경우의 수 — 갈래, 경계의 양쪽, 예외 | 로직 함수의 테스트. 갈래마다 하나, 경계는 양쪽 하나씩 |
| 화면이 그 로직에 연결됐는지 — 입력이 들어가고 결과가 보이는지 | 화면 테스트. 로직마다 **한 경우**, 그 경우의 결과는 모두 단언 |
| 사용자가 할 수 있는 동작과 그 결과 — 고르기, 되돌리기, 삭제, 다시 시도, 안내가 나타남 | 화면 테스트. 결과가 다른 동작마다 하나 |

- 줄이는 것은 같은 로직에 넣는 **입력**이지 사용자의 **동작**이 아니다. 고르기를 확인했어도 되돌리기는 따로 확인한다.
- 화면 테스트의 한 경우가 금액까지 확인하면, 로직 테스트에는 같은 입력을 다시 넣지 않는다.
- 갈래가 하나뿐인 로직은 화면 테스트만으로 충분하다. 함수 테스트를 따로 쓰지 않는다.
- **테스트를 줄여도 단언은 줄이지 않는다.** 한 상황의 결과가 여럿이면 그 테스트에서 모두 확인한다: 화면에 나타난 것과 사라진 것, 개수와 순서, 밖으로 나간 요청의 대상과 내용. 「주문했습니다」 문구만 확인하면 다른 주소로 주문해도 통과한다.
- **중복인지는 구현이 아니라 요구사항으로 가른다.** 요구사항이 따로 적은 조건(품절과 판매 종료)은 지금 코드에서 같은 갈래를 지나도 중복이 아니다. `it.each`에 한 줄씩 넣는다. 요구사항의 같은 조건에 값만 다른 입력은 중복이다(한도가 10,000원일 때 12,000원과 15,000원).

> 출처: Ham Vocke, [The Practical Test Pyramid — Avoid Test Duplication](https://martinfowler.com/articles/practical-test-pyramid.html)

### 3.5 커버리지 숫자에 대한 주의

Vitest의 `thresholds`는 경고가 아니라 못 미치면 실행을 실패시키는 기준이다. 그래서 **전체 수치에는 걸지 않고**
크리티컬 패스·도메인 로직 폴더에만 90% 이상으로 건다(`testing-vitest-setup.md` §Coverage 설정). 포장지 컴포넌트는 0%여도 무방하다.
"전체 N%" 달성을 위해 Must가 아닌 코드까지 테스트를 채우는 건 안티패턴이다.

***

## 4. 추천 스택

| 레이어 | 도구 | 대상 |
|--------|------|------|
| **Unit** | Vitest | 순수 함수, 유틸리티, 포맷터 |
| **Property** | Vitest + fast-check (`@fast-check/vitest`) | 로직의 규칙 — 왕복·불변식·액션 시퀀스·비동기 응답 순서 |
| **Component/Integration** | Vitest + RTL + MSW | Client Component, 폼, UI 상호작용, 훅 |
| **E2E** | Playwright | RSC, 라우팅, 결제/인증 등 크리티컬 패스 (`testing-e2e.md`) |
| **Visual** | Storybook + Chromatic | 디자인 시스템 컴포넌트 회귀 |

**컴포넌트 테스트 환경**: 기본은 jsdom이다([Next.js Vitest 가이드](https://nextjs.org/docs/app/guides/testing/vitest)의 설정과 같다). jsdom은 레이아웃을 계산하지 않으므로
크기·위치·스크롤·실제 포커스 이동이 결과를 정하는 컴포넌트는 [Vitest Browser Mode](https://vitest.dev/guide/browser/component-testing)나 E2E로 검증한다.
Vitest는 Browser Mode를 컴포넌트 테스트에 권하지만, 이미 jsdom을 쓰는 프로젝트를 통째로 옮기지는 않는다.

***

## 5. 작성 절차 — 테스트를 먼저 쓴다

| 작업 | 순서 |
|---|---|
| 버그 수정 | 신고된 상황을 재현해 실패하는 테스트부터 쓴다 |
| 입력과 출력이 분명한 로직 — 계산·파싱·검증·reducer | 테스트 먼저 |
| 동작이 확정된 화면 상호작용 — 제출·선택·에러 안내 | 테스트 먼저 |
| 화면 구조·동작을 아직 탐색하는 중 | 동작이 정해진 뒤 쓴다 |
| 스타일·정적 마크업·문구·설정값 | 테스트를 더하지 않는다(§3.3의 1) |
| 동작이 같은 리팩터링 | 기존 테스트를 고치지 않고 통과시킨다. 고칠 코드의 동작을 지키는 테스트가 없으면 지금 동작을 공개 인터페이스로 고정하는 테스트를 먼저 쓴다 |

더 넓은 범위에 TDD를 요구하는 다른 스킬이 함께 로드돼도 이 표를 따른다.

1. **동작 목록** — 구현을 보지 않고 요구사항에서 인터페이스, 사용자가 할 수 있는 동작(되돌리기·취소 포함), 상태, 예외를 뽑아 목록으로 적는다. 항목마다 「실패하면 누가 무엇을 겪는가」를 한 문장으로 적고, 못 적으면 목록에서 뺀다. 이어서 §3.4로 검사할 곳을 **한 곳** 정한다.
2. **실패 확인** — 한 항목(입력만 다른 같은 규칙은 `it.each` 한 묶음)의 테스트를 쓰고 실행한다. 기대값이 달라서 실패해야 한다. import 오류나 타입 오류로 실패한 것은 확인한 것이 아니다. 「어떤 입력이든 지키는 규칙」이 있으면 여기서 속성도 쓴다(`testing-property-based.md` §1).
3. **통과** — 테스트를 고치지 않고 구현해 통과시킨다. 테스트가 틀렸으면 요구사항의 어느 문장과 어긋나는지 보고에 적고 고친다.
4. **정리** — 통과한 상태에서 구조를 다듬고 다시 실행한다. 목록에 남은 항목으로 2부터 되풀이한다.
5. **망가뜨려 확인** — 이번에 쓰거나 고친 기능 코드를 한 곳씩 일부러 틀리게 바꿔 테스트를 돌린다.
   - **중요해 보이는 곳만 고르지 않는다.** 파일을 위에서 아래로 훑으며 조건마다 하나씩 바꾼다: `if`·삼항·`&&`·`??`, 비교와 경계, 안내·오류·로딩의 표시 조건, `disabled`·`aria-*`의 값, 계산과 정렬, 요청에 담는 값. 고치지 않은 코드, 스타일, 가짜 데이터와 가짜 서버는 뺀다.
   - 바꿀 곳을 목록으로 만들어 스크립트 하나로 한꺼번에 돌린다. 스크립트는 한 곳을 바꾸고, 테스트를 끝까지 돌려 **실패한 테스트 이름을 모두 적고**, 원래 내용으로 되돌린다(`git checkout`은 커밋하지 않은 작업까지 지운다).
   - 모두 통과했는데 사용자가 겪는 고장이면, 그 코드를 이미 지나는 테스트에 단언을 더한다. 지나는 테스트가 없을 때만 새로 쓴다.
6. **빼기** — 5의 기록에서 **혼자 실패한 적이 없는 테스트**를 찾는다. 그 테스트가 잡은 고장을 다른 테스트도 모두 잡았다는 뜻이므로 뺀다. 화면 테스트와 함께 실패한 함수 테스트, `it.each`의 줄도 따로 본다. 요구사항이 따로 적은 조건을 혼자 확인하는 테스트만 남긴다. 뺄 테스트에만 있던 단언은 남는 테스트로 옮기고, 다 뺀 뒤 5의 스크립트를 다시 돌려 놓치는 고장이 늘지 않았는지 본다.

보고에 「망가뜨린 곳 몇 개 / 처음에 놓친 곳 몇 개 / 단언을 더한 곳 / 뺀 테스트」를 한 줄로 적는다.

순서 자체보다 작고 고른 단위로 나아가는 것이 품질과 관련이 컸다. 목록을 한꺼번에 테스트로 옮기지 않는다.

> 출처: Kent Beck, [Canon TDD](https://tidyfirst.substack.com/p/canon-tdd) · Fucci 외, [A Dissection of the Test-Driven Development Process](https://arxiv.org/abs/1611.05994)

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
- **본문**: `// Given` `// When` `// Then` 주석으로 나눈다.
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
| 소스 파일을 문자열로 읽어 검사, 지운 속성·옛 경로가 「없음」을 확인 | 동작이 아니라 코드의 모양을 검사한다 |
| 상수·설정값을 그대로 다시 적은 단언, 구현의 계산식을 옮겨 적은 기대값 | 구현과 함께 틀리거나 함께 바뀌어 고장을 잡지 못한다. 기대값은 요구사항에서 직접 구한 값으로 쓴다 |
| 화면이 떴는지 확인하지 않고 「보이지 않는다」만 단언 | 로딩 중이거나 오류 화면이어도 통과한다. 그 화면에만 있는 요소를 `findBy`로 먼저 확인한 뒤 없음을 단언한다 |
| 정적 마크업의 문구·속성만 확인(「렌더링된다」, 「제목이 있다」) | 입력에 따라 바뀌는 것이 없다(§3.3의 1) |
| 다른 모듈이 이미 검증한 규칙, 공용 컴포넌트·라이브러리가 붙이는 속성을 다시 검사 | 같은 고장을 두 번 검사한다. 그 모듈의 테스트에 맡긴다 |
| `expect(setState).toHaveBeenCalled()`, 내부 핸들러 spy | 구현 세부사항 검증 (§1). props 콜백·경계 호출 검증은 허용 |
| userEvent로 표현할 수 있는 상호작용에 `fireEvent` 사용 | userEvent로 대체 (§6). userEvent가 지원하지 않는 이벤트에는 `fireEvent`를 쓴다 |
| Snapshot 남용 | 큰 스냅샷은 변경 시 무심코 update — 신뢰도 0 |
| `render`·`userEvent` 주변의 `act()` 수동 감싸기 | RTL이 이미 감싼다. 예외: `renderHook`의 `result.current` 함수 직접 호출, `vi.advanceTimersByTime` 등 RTL을 거치지 않는 상태 변경 |
| `vi.mock('../../components/Button')`, `vi.mock('./useModal')` | 자식 컴포넌트·내부 훅 모킹 — 통합 테스트의 의미 상실. `next/navigation` 같은 프레임워크 경계 모킹은 허용 |
| `cleanup()` 수동 호출 | `globals: true`면 RTL이 `afterEach`에 자동 등록 |
| 테스트 간 상태 공유 | 각 테스트는 독립적이어야 함 |

***

> 관련: [code-quality.md](code-quality.md) · [ci-cd.md](ci-cd.md) · [testing-vitest-setup.md](testing-vitest-setup.md) · [testing-msw.md](testing-msw.md) · [testing-component-patterns.md](testing-component-patterns.md) · [testing-nextjs.md](testing-nextjs.md) · [testing-property-based.md](testing-property-based.md) · [testing-e2e.md](testing-e2e.md)
