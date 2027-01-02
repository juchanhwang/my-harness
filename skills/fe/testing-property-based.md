# 속성 기반 테스트 (fast-check)

예시 테스트는 "이 입력이면 이 출력"이라는 점을 찍는다. 속성 기반 테스트(Property-Based Testing)는
"어떤 입력이든 이 규칙을 지킨다"를 적고, 라이브러리가 입력을 수백 개 생성해 규칙을 깨는 반례를 찾는다.
둘은 대체 관계가 아니라 보완 관계다. 이 파일은 언제 속성을 쓰는지, 어떻게 쓰는지를 다룬다.
`testing.md` §1(공개 인터페이스만 검증)은 속성에도 그대로 적용된다 — 속성은 입력과 출력에 대한 규칙이다.

***

## 목차

1. [언제 쓰나](#1-언제-쓰나) — 판단 기준, 맞는 곳·맞지 않는 곳
2. [설치와 버전](#2-설치와-버전) — fast-check 4/5, `@fast-check/vitest`
3. [기본 작성법](#3-기본-작성법) — `test.prop`, `fc.assert`
4. [속성 패턴 6종](#4-속성-패턴-6종) — 왕복, 불변식, 멱등, 단순 구현 비교, 액션 시퀀스, 비동기 순서
5. [생성기(arbitrary) 작성](#5-생성기arbitrary-작성) — 도메인 범위, 기본값 함정, 생성기를 좁혀도 되는 때
6. [반례 처리](#6-반례-처리) — 리포트 읽기, 재현, 예시 테스트로 고정
7. [빠진 속성 찾기 — 뮤테이션 테스트](#7-빠진-속성-찾기--뮤테이션-테스트)
8. [금지 사항](#8-금지-사항)

***

## 1. 언제 쓰나

**판단 기준: 규칙을 구현과 다른 방법으로 적을 수 있는가.** 기대값을 계산하려고 구현 로직을 테스트 안에
다시 쓰게 되면 속성이 아니다. 구현과 테스트가 같은 실수를 공유해 둘 다 틀려도 통과한다. 그럴 때는 예시 테스트로 남긴다.

```ts
// ❌ BAD: 구현을 베낀 "속성" — 구현이 틀리면 테스트도 똑같이 틀린다
test.prop([fc.nat()])('VIP 할인', (price) => {
  expect(vipPrice(price)).toBe(Math.floor(price * 0.9));
});

// ✅ GOOD: 값 자체(10%)는 예시로 못 박고, 구현과 무관한 규칙만 속성으로 적는다
it('VIP는 10,000원 상품을 9,000원에 산다', () => {
  expect(vipPrice(10_000)).toBe(9_000);
});
test.prop([fc.nat()])('할인가는 0 이상, 원가 이하다', (price) => {
  const discounted = vipPrice(price);
  expect(discounted).toBeGreaterThanOrEqual(0);
  expect(discounted).toBeLessThanOrEqual(price);
});
```

### 잘 맞는 곳

| 대상 | 패턴(§4) | 예 |
|---|---|---|
| 직렬화·파싱 | 왕복 | URL 쿼리 ↔ 필터 상태, 폼 값 ↔ API payload, 날짜 문자열 ↔ Date |
| 정렬·필터·페이지네이션 유틸 | 불변식 | 결과 길이 ≤ 입력 길이, 원소 보존, 페이지를 이으면 전체 목록 |
| 포맷터·정규화 | 불변식, 멱등 | 포맷 결과에 `NaN`·`undefined`가 없음, `normalize(normalize(x)) = normalize(x)` |
| 검증 로직 | 불변식 | 규칙을 만족하도록 생성한 값은 통과, 위반하도록 생성한 값은 거부 |
| 최적화한 구현 | 단순 구현 비교 | 인덱스를 쓰는 검색 = 단순 `filter` 결과 |
| reducer·상태 머신·스토어 | 액션 시퀀스 | 어떤 액션 순서로도 수량 ≥ 1, 총액 = Σ 단가×수량 |
| 겹칠 수 있는 비동기 요청 | 비동기 순서 | 자동완성에서 응답이 어떤 순서로 와도 마지막 검색어의 결과가 남는다 |

### 맞지 않는 곳 — 예시 테스트로 쓴다

| 대상 | 이유 |
|---|---|
| RTL 컴포넌트·통합 테스트 | 시나리오 자체가 명세다. 렌더를 100번 반복하면 느리다. 컴포넌트에 넘기는 변환 로직을 순수 함수로 빼서 그 함수에 속성을 건다. 예외는 응답 순서 버그다(§4.6) |
| E2E(Playwright), MSW 경계 | 실행 한 번이 비싸고, 무작위 네트워크 응답은 대개 의미가 없다 |
| 버그 회귀 테스트 | 그 입력이 테스트의 이유다. 반례를 찾았어도 고정은 예시로 한다(§6) |
| 값 자체가 정책인 규칙 | "VIP 10%", "0원은 '무료'"는 숫자·문구가 명세다. 속성은 그 위에 덧댄다 |
| 정답 판정 기준이 없는 것 | 디자인대로 그려졌는지, 외부 API가 바뀐 응답에 무엇이 맞는지. 계약 테스트·Visual regression 영역 |
| 모든 경로에서 지켜야 하는 규칙 | "인증한 세션만 주문을 조회한다"는 앞으로 생길 경로까지 테스트로 덮을 수 없다. 인증 함수만 만들 수 있는 타입(branded type)을 조회 함수의 인자로 요구한다 |

한 파일에 둘을 함께 둔다. **구체 규칙·회귀는 예시, 일반 규칙은 속성.**

> 패턴 출처: John Hughes, "How to Specify It!" (TFP 2019) https://doi.org/10.1007/978-3-030-47147-7_4 ·
> Scott Wlaschin, https://fsharpforfunandprofit.com/posts/property-based-testing-2/

***

## 2. 설치와 버전

```bash
pnpm add -D fast-check @fast-check/vitest
```

JS/TS에서 쓸 라이브러리는 fast-check 하나다. jsverify(마지막 릴리스 2018)와 testcheck(2017)는 유지보수가 멈췄다.

| 패키지 | 고르는 기준 |
|---|---|
| `fast-check` | 최신 안정판. v5부터 ESM 전용이고 `moduleResolution`이 `bundler`·`nodenext`여야 한다. 맞출 수 없는 프로젝트만 v4를 쓴다 |
| `@fast-check/vitest` | 버전마다 지원하는 Vitest가 다르다. `npm view @fast-check/vitest peerDependencies`로 확인한다 |

설치 전에 프로젝트의 `fast-check` 버전을 확인하고, 그 버전의 문법으로 쓴다(§3의 v4/v5 차이).
4 → 5 이행은 공식 codemod를 쓴다: https://fast-check.dev/docs/migration-guide/from-4.x-to-5.x/

**Zod 스키마에서 생성기 자동 생성은 쓰지 않는다.** `zod-fast-check`는 zod 4·fast-check 4 이상을 지원하지 않는다
(peer `fast-check <4.0.0`). 생성기는 `fc.record`로 직접 쓴다(§5).

***

## 3. 기본 작성법

Vitest에서는 `@fast-check/vitest`의 `test.prop`을 기본으로 쓴다. 공식 문서가 권하는 방식이고 v4·v5 문법이 같다.
`globals: true`의 전역 `test`에는 `.prop`이 없으므로 `test`·`fc`를 이 패키지에서 import한다.

```ts
import { test, fc } from '@fast-check/vitest';

// 레코드 문법 — 인자가 둘 이상이면 이름이 붙어 읽기 쉽다
test.prop({ items: fc.array(fc.integer()), pageSize: fc.integer({ min: 1, max: 50 }) })(
  '페이지를 순서대로 이으면 원래 목록이 된다',
  ({ items, pageSize }) => {
    const pages = paginate(items, pageSize);
    expect(pages.flat()).toEqual(items);
  },
);

// 옵션은 두 번째 인자 — numRuns, seed 등
test.prop([fc.string()], { numRuns: 500 })('정규화는 멱등이다', (s) => {
  expect(normalize(normalize(s))).toBe(normalize(s));
});
```

- predicate는 `expect`로 단언한다. `false`를 반환해도 실패하지만, `expect`가 어떤 값이 달랐는지 보여 준다.
- predicate 안에서 생성된 입력을 변경하지 않는다. shrink(반례 축소)가 같은 값을 재사용한다.
- `it` 설명은 `testing.md` §7처럼 규칙을 사람 말로 쓴다: `'어떤 필터든 URL로 바꿨다 되돌리면 같다'`.

`fc.assert`를 직접 쓸 때(모델 기반 테스트, 테스트 하나에 여러 속성)는 **항상 `await`한다.**

| | fast-check 5 | fast-check 4 |
|---|---|---|
| import | `import * as fc from 'fast-check'` (default import 없음) | 같게 쓴다 |
| 실행 | `await fc.assert(fc.property(arb, predicate))` — 항상 Promise | `await fc.assert(fc.asyncProperty(arb, predicate))` — 공식 이행 가이드 권장 |
| predicate 인자 | 생성값 뒤에 실행 컨텍스트가 붙는다. optional·rest 파라미터 함수를 그대로 넘기지 말고 `(v) => isValid(v)`로 감싼다 | — |

v5에서 `await`를 빠뜨리면 그 테스트는 통과로 표시되고, 실행은 어느 속성이 깨졌는지 모르는 `Unhandled Rejection`으로 실패한다. ESLint `@typescript-eslint/no-floating-promises`를 켠다.

***

## 4. 속성 패턴 6종

### 4.1 왕복 — `decode(encode(x)) = x`

```ts
const profileFormArb = fc.record({
  nickname: fc.string({ unit: 'grapheme', minLength: 1, maxLength: 20 }),
  birthDate: fc.date({ min: new Date('1900-01-01'), max: new Date('2025-12-31'), noInvalidDate: true }),
  marketingAgreed: fc.boolean(),
  interests: fc.uniqueArray(fc.constantFrom('fashion', 'food', 'travel')),
});

test.prop([profileFormArb])('어떤 폼 값이든 API payload로 바꿨다 되돌리면 같다', (form) => {
  expect(fromPayload(toPayload(form))).toEqual(form);
});
```

반대 방향(`encode(decode(s)) = s`)은 대개 성립하지 않는다. 같은 값을 표현하는 문자열이 여럿이기 때문이다.

### 4.2 불변식 — 결과가 항상 지키는 조건

정렬이면 "오름차순이다" + "원소가 보존된다" + "입력을 바꾸지 않는다"처럼 **여러 불변식을 함께** 건다. 첫째만 걸면
`() => []`가, 둘째까지 걸면 입력을 제자리에서 바꾸는 `xs.sort()`가 통과한다. 규칙을 적은 뒤 **그 규칙만 지키는 엉터리 구현을 떠올려 보고**, 떠오르면 그것을 막는 규칙을 더한다. 원소 보존을 확인할 때 검사 대상(`sort`)을 쓰지 않는다 — 개수 세기처럼 다른 방법을 쓴다.

### 4.3 멱등 — `f(f(x)) = f(x)`

trim, normalize, dedupe, 이미 정렬된 목록 재정렬.

### 4.4 단순 구현 비교 (테스트 오라클)

최적화한 구현을, 느리지만 뻔히 맞는 구현과 비교한다. 비교 대상은 **구현을 복사한 것이 아니라 더 단순한 다른 알고리즘**이어야 한다.

```ts
test.prop([fc.array(productArb), fc.string()])('인덱스 검색 = 단순 필터', (products, q) => {
  expect(searchWithIndex(buildIndex(products), q)).toEqual(products.filter((p) => p.name.includes(q)));
});
```

### 4.5 액션 시퀀스 — reducer·상태 머신

무작위 액션 배열을 reducer에 흘려 넣고, 매 단계의 상태가 규칙을 지키는지 본다.
예: 표의 행 선택 상태 — "선택된 ID는 항상 현재 행 목록 안에 있다".

```ts
const rowIdArb = fc.constantFrom('r1', 'r2', 'r3'); // 적은 ID로 같은 행 충돌을 자주 만든다
const actionArb: fc.Arbitrary<SelectionAction> = fc.oneof(
  fc.record({ type: fc.constantFrom('toggle' as const, 'deleteRow' as const), id: rowIdArb }),
  fc.record({ type: fc.constant('addRow' as const), id: rowIdArb }),
  fc.constantFrom({ type: 'selectAll' as const }, { type: 'clear' as const }),
);

test.prop([fc.array(actionArb)])('어떤 액션 순서로도 선택된 행은 목록 안에 있다', (actions) => {
  let state = initialSelection;
  for (const action of actions) {
    state = selectionReducer(state, action);
    expect(state.selected.every((id) => state.rows.includes(id))).toBe(true);
  }
});
```

- 매 단계마다 확인한다. 마지막 상태만 보면 중간에 깨졌다가 우연히 복구된 경우를 놓친다.
- ID 공간을 작게 잡는다. `fc.string()`으로 ID를 만들면 같은 행을 두 번 다루는 경우가 거의 생기지 않는다.
- 클래스·스토어처럼 상태를 내부에 가진 대상은 `fc.commands` + `fc.modelRun`(비동기는 `fc.asyncModelRun`)으로
  단순한 모델과 실제 구현을 나란히 실행한다: https://fast-check.dev/docs/guides/model-based-testing/

### 4.6 비동기 순서 — 응답이 뒤바뀌어도 지키는 규칙

늦게 도착한 옛 응답이 최신 결과를 덮는 버그는, 응답이 늘 보낸 순서로 오는 예시 테스트로는 잡히지 않는다.
`fc.scheduler()`가 완료 순서를 바꿔 가며 실행한다.

```ts
it('응답이 어떤 순서로 와도 마지막 검색어의 결과가 남는다', async () => {
  const queriesArb = fc.uniqueArray(fc.constantFrom('a', 'ab', 'abc'), { minLength: 2 });
  await fc.assert(
    fc.asyncProperty(fc.scheduler(), queriesArb, async (s, queries) => {
      const search = createSearch(s.scheduleFunction(async (q: string) => `${q}의 결과`));
      await s.waitFor(Promise.all(queries.map((q) => search.run(q))));
      expect(search.current()).toBe(`${queries.at(-1)}의 결과`);
    }),
  );
});
```

요청 로직이 컴포넌트 안에만 있어 꺼내기 어려우면 `fc.scheduler({ act })`와 RTL `render`를 함께 쓴다. 이 경우에는 `numRuns`를 줄여 실행 시간을 맞춘다.
— [race condition 가이드](https://fast-check.dev/docs/guides/race-conditions/)

***

## 5. 생성기(arbitrary) 작성

### 도메인 범위를 생성기에 적는다

| 도메인 | 생성기 |
|---|---|
| 유니언 리터럴 | `fc.constantFrom('all', 'pending')` — 첫 값이 축소 목표 |
| 객체 | `fc.record({...})`. 선택 필드는 `{ requiredKeys: [...] }` |
| 1부터 시작하는 페이지 | `fc.integer({ min: 1, max: 10_000 })` |
| 중복 없는 목록 | `fc.uniqueArray(arb, { selector: (x) => x.id })` |
| 여러 형태 중 하나 | `fc.oneof(a, b, c)` — 첫 생성기가 우대된다 |

### 기본값 함정

| 생성기 | 기본 동작 | 막으려면 |
|---|---|---|
| `fc.double()` / `fc.float()` | `NaN`, `±Infinity`를 생성한다 | `{ noNaN: true, noDefaultInfinity: true }` |
| `fc.date()` | Invalid Date를 생성한다 | `{ noInvalidDate: true }` |
| `fc.string()` | ASCII만 생성한다 | 한글·이모지가 들어올 수 있으면 `{ unit: 'grapheme' }` |
| `fc.option(arb)` | 빈 값이 `null`이다 | `undefined`가 필요하면 `{ nil: undefined }` |
| `fc.integer()` | int32 전체 범위 | 도메인 범위를 `min`·`max`로 |

v4에서 삭제된 `fc.unicodeString`·`fc.asciiString`·`fc.hexaString`을 쓰지 않는다. `fc.string({ unit })`으로 대체됐다.

### `.filter`·`fc.pre`보다 생성기 옵션

`.filter`와 `fc.pre`는 생성한 뒤 버린다. 조건이 까다로우면 `fc.pre`는 버린 값이 너무 많아 속성이 실패하고(`too many pre-condition failures encountered`),
`.filter`는 맞는 값을 찾을 때까지 생성해 느려지거나 끝나지 않는다.
`fc.string().filter((s) => s.length >= 2)` 대신 `fc.string({ minLength: 2 })`를 쓴다.

### 생성기를 좁혀도 되는 때

반례가 나왔을 때 그 입력을 생성기에서 빼기 전에 **"이 입력이 실제로 들어올 수 있는가"**를 묻는다.

- **들어올 수 있다** → 구현의 버그다. 생성기를 좁혀 반례를 숨기지 않는다. 사용자에게 반례를 보고하고 수정하거나 결정을 받는다.
- **들어올 수 없다**(타입·검증 계층이 이미 막는다) → 그 제약을 생성기에 적고, 왜 제외했는지 주석으로 남긴다.
  예: `fc.string({ minLength: 1 }) // 빈 태그는 입력 폼에서 막는다 (TagInput.tsx)`.
- **판단할 근거가 없다** → 임의로 정하지 않는다. 반례와 두 해석을 함께 보고한다.

***

## 6. 반례 처리

실패 리포트는 이렇게 생겼다(https://fast-check.dev/docs/get-started/quick-start/read-test-reports/).

```txt
Property failed after 7 tests
{ seed: 1299932763, path: "6:2:1", endOnFailure: true }
Counterexample: [{"nickname":" ","birthDate":"1900-01-01T00:00:00.000Z","marketingAgreed":false,"interests":[]}]
Shrunk 4 time(s)
```

- `Counterexample`은 shrink를 거친 **최소 반례**다. 원인은 대개 여기서 바로 보인다.
- 재현은 둘째 줄 객체를 옵션에 그대로 넣는다: `test.prop([arb], { seed: 1299932763, path: '6:2:1', endOnFailure: true })`.
  디버깅이 끝나면 `seed`·`path`를 지운다. 남겨 두면 매번 같은 입력만 돌아 무작위 탐색이 멈춘다.

반례를 찾으면:

1. §5 「생성기를 좁혀도 되는 때」로 버그인지, 도메인 밖 입력인지 판단한다.
2. 버그면 **반례를 이름 붙은 예시 테스트로 고정**한다. 회귀 테스트는 그 입력이 이유이므로 읽히는 형태가 낫다.
   `it('공백만 있는 닉네임도 payload 왕복 후 그대로다', ...)`.
3. 테스트를 먼저 실패시킨 뒤 구현을 고친다. 고칠 권한이 없는 작업(테스트만 요청받음)이면 반례를 보고한다.

간헐적으로 실패하는 속성은 플레이키가 아니라 **드물게 생성되는 반례를 찾은 것**이다. 재시도로 덮지 않는다.

***

## 7. 빠진 속성 찾기 — 뮤테이션 테스트

속성을 빠짐없이 쓰기는 어렵다. 뮤테이션 테스트는 구현을 일부러 망가뜨린 변종(비교 연산자 뒤집기, 배열을 `[]`로 바꾸기 등)을
만들고, **테스트가 여전히 통과하는 변종(살아남은 뮤턴트)**을 보여 준다. 살아남은 뮤턴트는 빠진 속성을 가리킨다.
`[...xs]`를 `[]`로 바꾼 변종이 살면 "원소를 보존한다"는 속성이 없다는 뜻이다.

```bash
npm init stryker@latest   # stryker.config.mjs 생성
npx stryker run
```

```js
// stryker.config.mjs
export default {
  testRunner: 'vitest',
  plugins: ['@stryker-mutator/vitest-runner'], // pnpm에서는 자동으로 찾지 못해 "Cannot find TestRunner plugin"으로 끝난다
  mutate: ['src/lib/pricing/**/*.ts'],
};
```

- 도구: StrykerJS + `@stryker-mutator/vitest-runner`(https://stryker-mutator.io/docs/stryker-js/vitest-runner/). TypeScript 지원.
- 변종마다 테스트를 다시 돌려 느리다. 결제·권한·가격 계산 같은 **핵심 모듈만** `mutate`로 지정해 로컬이나 야간 CI에서 돌린다. PR마다 전체로 돌리지 않는다.
  PR에서 볼 때는 바뀐 줄만 지정한다(`npx stryker run --mutate src/lib/pricing/discount.ts:10-42`). Google도 리뷰 때 바뀐 코드만 변형한다: https://arxiv.org/abs/2102.11378
- 점수를 통과 기준으로 쓰지 않는다. 살아남은 뮤턴트를 하나씩 보고 빠진 규칙인지, 동작이 같은 변형인지 판단한다.
- Vitest Browser Mode는 지원하지 않는다.
- **`test.prop`을 쓰면 seed 고정이 필수다.** `test.prop`은 테스트 이름에 `(with seed=…)`를 붙이는데, Stryker는 첫 실행 때의 이름으로
  변종마다 돌릴 테스트를 고른다. seed가 바뀌면 이름이 어긋나 속성이 실행되지 않고, 변종이 잡히지 않은 채 살아남는다.
  `fc.assert`만 쓰면 이름은 바뀌지 않지만, 변종의 판정이 실행마다 달라지지 않도록 고정하는 것을 권한다(공식 문서에 명시된 권고는 아니다 — 추론).
- seed는 뮤테이션 전용 setup 파일에서 `fc.configureGlobal({ seed: <고정값> })`으로 고정한다. 평소 setup에 두면 무작위 탐색이 멈춘다(§6).
  그 setup을 쓰는 Vitest 설정 파일을 따로 만들어 `stryker.config.mjs`의 `vitest: { configFile: '…' }`로 지정한다.

***

## 8. 금지 사항

| 패턴 | 이유 |
|---|---|
| 기대값을 구현과 같은 식으로 계산하는 속성 | 구현과 함께 틀린다(§1) |
| 반례를 피하려고 생성기를 좁히기 | 버그를 숨긴다(§5) |
| 불변식 하나만 거는 속성(정렬에 "오름차순"만) | `() => []` 같은 가짜 구현도 통과한다(§4.2) |
| `await` 없는 `fc.assert` | v5에서 테스트는 통과로 표시되고 원인 모를 Unhandled Rejection만 남는다(§3) |
| `import fc from 'fast-check'` | v5에 default export가 없다 |
| `fc.unicodeString`·`fc.asciiString` 등 | v4에서 삭제됐다. `fc.string({ unit })` |
| 속성 안에서 RTL `render` | 100회 렌더로 느리다. 로직을 순수 함수로 뺀다. 응답 순서 버그만 예외다(§4.6) |
| 속성 안에서 `Date.now()`·`Math.random()` | 같은 입력에 다른 결과가 나와 축소·재현이 깨진다. 시간·랜덤은 인자로 주입한다 |
| 디버깅용 `seed`·`path`를 커밋 | 무작위 탐색이 멈춘다(§6) |
| 실패한 속성을 재시도로 덮기 | 드문 반례를 버린다(§6) |

***

> 관련: [testing.md](testing.md) · [testing-vitest-setup.md](testing-vitest-setup.md) ·
> fast-check 문서 https://fast-check.dev/docs/reference/properties/ ·
> Vitest 연동 https://fast-check.dev/docs/get-started/setting-up-your-test-environment/property-based-testing-with-vitest/
