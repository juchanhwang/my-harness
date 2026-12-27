# Libraries

> 핵심 메시지: **"토스 오픈소스를 적극 활용한다. 검증된 도구가 직접 만든 것보다 낫다."**

## 목차

- [1. es-toolkit — Lodash 대체](#1-es-toolkit--lodash-대체) — 마이그레이션, 주요 기능
- [2. overlay-kit — 선언적 오버레이 관리](#2-overlay-kit--선언적-오버레이-관리) — `overlay.openAsync`
- [3. SLASH(`@toss/*`) — 새로 쓰지 않는다](#3-slashtoss--새로-쓰지-않는다)
- [4. es-hangul — 한글 처리](#4-es-hangul--한글-처리)
- [❌ 안티패턴](#-안티패턴)

***

## 1. es-toolkit — Lodash 대체

> "최대 97% 작은" 번들 크기, 2-3x 빠른 런타임 성능. TypeScript 내장, 완벽한 트리셰이킹.

```tsx
// ❌ Lodash
import _ from 'lodash';
_.debounce(fn, 300);
_.groupBy(items, 'category');

// ✅ es-toolkit
import { debounce, groupBy } from 'es-toolkit';
debounce(fn, 300);
groupBy(items, (item) => item.category);
```

### 마이그레이션

import 경로만 바꿔서 옮길 때는 **`es-toolkit/compat`**을 쓴다. 기본 `es-toolkit`은 Lodash와 인자가 달라, `groupBy(items, 'category')`처럼 문자열을 넘기면 에러가 나고 `get`·`isEmpty`는 아예 없다.

```tsx
// 1단계: 동작을 유지한 채 교체
import { debounce, groupBy } from 'es-toolkit/compat';

// 2단계: 함수별로 es-toolkit으로 옮긴다 (번들이 더 작다)
import { debounce, groupBy } from 'es-toolkit';
```

### 주요 기능

| 카테고리 | 함수 |
|----------|------|
| 배열 | `chunk`, `uniq`, `groupBy`, `difference`, `intersection` |
| 객체 | `pick`, `omit`, `merge`, `cloneDeep` |
| 함수 | `debounce`, `throttle`, `once`, `memoize` |
| 타입 가드 | `isNil`, `isString`, `isNumber` |

***

## 2. overlay-kit — 선언적 오버레이 관리

모달, 바텀시트, 다이얼로그를 `useState` 보일러플레이트 없이 관리한다.

앱 루트에 [`<OverlayProvider>`](https://overlay-kit.slash.page/ko/api/components/overlay-provider)를 한 번만 둔다. 없으면 에러 없이 아무것도 뜨지 않고, `overlay.openAsync`의 Promise는 끝나지 않는다.

```tsx
// ❌ 기존 방식 — useState 보일러플레이트
function Component() {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <>
      <button onClick={() => setIsOpen(true)}>열기</button>
      <Dialog open={isOpen} onClose={() => setIsOpen(false)}>
        {/* ... */}
      </Dialog>
    </>
  );
}

// ✅ overlay-kit
import { overlay } from 'overlay-kit';

function Component() {
  const handleClick = () => {
    overlay.open(({ isOpen, close }) => (
      <Dialog open={isOpen} onClose={close}>
        {/* ... */}
      </Dialog>
    ));
  };

  return <button onClick={handleClick}>열기</button>;
}
```

### Promise 기반 패턴 — `overlay.openAsync`

결과 값을 받아야 하는 오버레이는 `overlay.openAsync<T>`로 연다. `close(value)`에 넘긴 값이 Promise의 결과가 된다(1.3.0부터).

```tsx
// 확인 다이얼로그
const confirmed = await overlay.openAsync<boolean>(({ isOpen, close }) => (
  <ConfirmDialog
    open={isOpen}
    onConfirm={() => close(true)}
    onCancel={() => close(false)}
  />
));

if (confirmed) {
  await deleteItem(id);
}
```

> ⚠️ `overlay.open`은 Promise가 아니라 오버레이 ID(문자열)를 바로 반환하고, 타입 인자도 받지 않는다. `close`도 인자를 받지 않는다. `await overlay.open(...)`으로 쓰면 사용자가 고르기 전에 ID 문자열이 들어와 `if (confirmed)`가 참이 된다.
>
> 출처: [overlay-kit 공식 문서 › overlay.openAsync](https://overlay-kit.slash.page/ko/api/utils/overlay-open-async) 「`close` 함수로 전달한 값을 반환해요.」, [overlay.open](https://overlay-kit.slash.page/ko/api/utils/overlay-open) 「오버레이의 고유한 ID를 문자열로 반환해요.」

***

## 3. SLASH(`@toss/*`) — 새로 쓰지 않는다

`toss/slash` 저장소는 보관(archived)됐고 `@toss/react`는 React 18까지만 지원한다. 이미 쓰는 프로젝트가 아니면 아래로 대신한다.

| 하려던 일 | 대신 쓸 것 |
|---|---|
| 쿼리 파라미터 (`useQueryParam`) | `nuqs` — [state-management.md](state-management.md) |
| 퍼널 (`@toss/use-funnel`) | [`@use-funnel/browser`](https://github.com/toss/use-funnel) (Next.js Pages Router는 `@use-funnel/next`) |
| 숫자 포맷 (`formatNumber`) | `Intl.NumberFormat` |
| 요청 재시도 (`retryRequestsOf`) | TanStack Query `retry` |
| 전화번호·이메일 검증 | Zod 스키마 |

***

## 4. es-hangul — 한글 처리

한글 초성 검색, 조사 처리 등 한글 특화 기능. ESM 기반, TypeScript 내장.

> v2에서 실행해 확인했다. v1의 `chosungIncludes`는 v2에서 제거됐고, `disassemble`은 배열이 아니라 문자열을 반환한다.

```tsx
import { disassemble, disassembleToGroups, getChoseong, josa } from 'es-hangul';

// 초성 검색 — 초성을 뽑아 includes로 비교
getChoseong('프론트엔드'); // 'ㅍㄹㅌㅇㄷ'
getChoseong('프론트엔드').includes('ㅍㄹㅌ'); // true

// 한글 분해
disassemble('토스'); // 'ㅌㅗㅅㅡ'
disassembleToGroups('토스'); // [['ㅌ', 'ㅗ'], ['ㅅ', 'ㅡ']]

// 조사 처리
josa('토스', '이/가'); // '토스가'
josa('서울', '이/가'); // '서울이'
```

***

## ❌ 안티패턴

* **Lodash 전체 import**: `import _ from 'lodash'` → es-toolkit 사용
* **모달 상태를 수동 관리**: overlay-kit 사용
* **한글 처리 직접 구현**: es-hangul 사용
* **검증되지 않은 라이브러리**: 번들 크기, 유지보수 상태, 타입 지원 확인

***

> 📎 관련: [build-optimization.md](build-optimization.md) · [performance-react-rendering.md](performance-react-rendering.md)
