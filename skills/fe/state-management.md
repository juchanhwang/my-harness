# State Management

> 상태를 올바르게 분류하고, 각 상태에 맞는 도구를 사용한다.

## 목차

1. [1. 상태 분류](#1-상태-분류) — 서버/전역/로컬/URL/Server Action 상태와 판단 흐름
2. [2. Zustand — 클라이언트 전역 상태](#2-zustand--클라이언트-전역-상태) — Selector, Slice 패턴
3. [3. TanStack Query — 서버 상태](#3-tanstack-query--서버-상태) — 낙관적 업데이트
4. [4. URL 상태](#4-url-상태) — 필터/페이지네이션, searchParams
5. [5. 선언적 상태 전이](#5-선언적-상태-전이) — useReducer, 타입 안전 상태 머신
6. [6. 안티패턴](#6-안티패턴)
7. [Server Actions 패턴 (Next.js App Router)](#server-actions-패턴-nextjs-app-router) — useActionState

***

## 1. 상태 분류

| 분류                   | 설명                   | 도구                   | 예시                |
| -------------------- | -------------------- | -------------------- | ----------------- |
| **서버 상태**            | 서버에서 가져온 데이터         | TanStack Query       | 주문 목록, 사용자 정보     |
| **클라이언트 전역 상태**      | 앱 전체에서 공유하는 클라이언트 상태 | Zustand              | 테마, 사이드바 열림 여부 |
| **UI 로컬 상태**         | 컴포넌트 내부 상태           | useState/useReducer  | 단일 입력값, 드롭다운 열림  |
| **URL 상태**           | URL에 반영되는 상태         | Next.js searchParams | 필터, 페이지네이션, 정렬    |
| **Server Action 상태** | 폼 제출/mutation의 서버 응답 | useActionState       | 폼 에러, 서버 검증 결과    |

### 판단 흐름

1~3번은 지금 몇 개가 쓰는지와 관계없이 **값의 성격**으로, 4~5번은 쓰는 범위로 정한다. 위에서부터 확인하고 처음 해당하는 곳에 둔다.

```
1. 서버에서 가져온 값인가? (로그인한 사용자 정보 포함) → TanStack Query
2. 링크로 열어도 같아야 하는가? (필터, 페이지)         → URL 상태 (§4)
3. 앱 어디서나 같은 값인가? (테마, 사이드바)           → 전역 store. 지금 쓰는 곳이 둘뿐이어도 바로 둔다
4. 한 컴포넌트만 쓰는가?                               → useState/useReducer
5. 한 화면이나 한 흐름(결제 단계) 안에서 여럿이 쓰는가? → 가장 가까운 공통 부모 → 합성 → Context
```

- **1번**: 서버 컴포넌트가 그리기만 하는 데이터는 상태로 두지 않는다([async-patterns.md §5](async-patterns.md#5-서버-컴포넌트-데이터-패칭)). Server Action 폼의 제출 결과는 `useActionState`로 받는다.
- **2번**: 새로고침 뒤에 남기만 하면 되는 값(테마)은 URL에 두지 않는다. 3~5번으로 위치를 정하고 저장만 더한다(전역 store면 §2 `persist`).
- **3번**: 프로젝트에 이미 있는 전역 store를 쓴다. 단, 서버가 초깃값을 정하는 값(쿠키에 저장한 테마)은 §2의 요청별 store를 쓴다. store 라이브러리가 없으면 둘 다 앱 루트의 Context를 쓴다. "나중에 전역이 될 것 같다"는 이유로는 올리지 않는다.
- **5번**: 배치 방법은 [state-colocation.md](state-colocation.md)를 따른다.

***

## 2. Zustand — 클라이언트 전역 상태

### 기본 패턴

```tsx
// stores/settings-store.ts
import { create } from 'zustand';
import { persist, devtools } from 'zustand/middleware';

interface SettingsState {
  theme: 'light' | 'dark';
  isSidebarOpen: boolean;
  setTheme: (theme: 'light' | 'dark') => void;
  toggleSidebar: () => void;
}

export const useSettingsStore = create<SettingsState>()(
  devtools(
    persist(
      (set) => ({
        theme: 'light',
        isSidebarOpen: true,
        setTheme: (theme) => set({ theme }),
        toggleSidebar: () => set((state) => ({ isSidebarOpen: !state.isSidebarOpen })),
      }),
      {
        name: 'settings-storage',
        partialize: (state) => ({ theme: state.theme }), // 저장할 필드만 고른다
      }
    )
  )
);
```

- **`persist`에 토큰·세션·개인정보를 넣지 않는다.** 기본 저장소가 `localStorage`라 XSS 한 번이면 모두 읽힌다. 세션은 서버가 `httpOnly` 쿠키로 관리하고([security.md §6](security.md#6-인증-토큰-저장)), 로그인한 사용자 정보는 서버 상태이므로 TanStack Query로 다룬다.
- **SSR(Next.js)에서는 `skipHydration: true`를 켜고** 마운트 뒤 `useEffect`에서 `useSettingsStore.persist.rehydrate()`를 부른다(공식 권장). 이 설정 없이 렌더 중에 `useSettingsStore.getState()`로 저장값을 읽으면 서버 HTML과 달라 hydration 에러가 난다. 훅 selector로 읽으면 에러는 나지 않는다. 어느 쪽이든 첫 화면은 초기값이었다가 저장값으로 바뀐다.
- **서버가 초깃값을 정하는 값(쿠키에 저장한 테마, 라우트 파라미터)은 전역 store에 넣지 않는다.** 서버에서는 모듈 store를 여러 요청이 공유해 다른 사용자에게 값이 보일 수 있다. 요청마다 `createStore`로 만들어 Context로 전달한다([Zustand · Next.js](https://zustand.docs.pmnd.rs/learn/guides/nextjs)).

> 📎 출처: [Zustand · persist](https://zustand.docs.pmnd.rs/reference/middlewares/persist) · [Zustand · SSR and hydration](https://zustand.docs.pmnd.rs/learn/guides/ssr-and-hydration) · [OWASP · HTML5 Security (Local Storage)](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html#local-storage)

### Selector 패턴 — 불필요한 리렌더링 방지

```tsx
// ❌ 전체 store 구독 — store의 어떤 값이 변해도 리렌더링
const { theme } = useSettingsStore();

// ✅ selector로 필요한 값만 구독
const theme = useSettingsStore((state) => state.theme);
const isDark = useSettingsStore((state) => state.theme === 'dark');

// ❌ selector가 매번 새 객체를 반환 — Zustand 5에서는 무한 렌더링으로 죽는다
const { theme, setTheme } = useSettingsStore((state) => ({ theme: state.theme, setTheme: state.setTheme }));

// ✅ 여러 값을 묶어 받을 때는 useShallow
import { useShallow } from 'zustand/react/shallow';
const { theme, setTheme } = useSettingsStore(
  useShallow((state) => ({ theme: state.theme, setTheme: state.setTheme })),
);
```

### Slice 패턴 — 큰 store 분리

```tsx
// stores/slices/ui-slice.ts
import type { StateCreator } from 'zustand';

interface UISlice {
  sidebarOpen: boolean;
  toggleSidebar: () => void;
}

// 첫 타입 인자는 합친 store 전체, 마지막은 이 slice
export const createUISlice: StateCreator<UISlice & NotificationSlice, [], [], UISlice> = (set) => ({
  sidebarOpen: true,
  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
});

// stores/slices/notification-slice.ts
interface NotificationSlice {
  notifications: Notification[];
  addNotification: (n: Notification) => void;
  clearNotifications: () => void;
}

export const createNotificationSlice: StateCreator<
  UISlice & NotificationSlice, [], [], NotificationSlice
> = (set) => ({
  notifications: [],
  addNotification: (n) =>
    set((state) => ({ notifications: [...state.notifications, n] })),
  clearNotifications: () => set({ notifications: [] }),
});

// stores/app-store.ts — 합성
export const useAppStore = create<UISlice & NotificationSlice>()((...a) => ({
  ...createUISlice(...a),
  ...createNotificationSlice(...a),
}));
```

***

## 3. TanStack Query — 서버 상태

### 핵심 개념

서버 상태는 **캐시**다. TanStack Query는 서버 데이터의 캐싱, 동기화, 무효화를 자동으로 관리한다.

```tsx
// hooks/useOrders.ts
import { useSuspenseQuery, useMutation, useQueryClient } from '@tanstack/react-query';

// 조회
export function useOrders(filters: OrderFilters) {
  return useSuspenseQuery({
    queryKey: ['orders', 'list', filters],
    queryFn: () => fetchOrders(filters),
    staleTime: 30_000,
  });
}

// 생성
export function useCreateOrder() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: createOrder,
    onSuccess: () => {
      // 주문 목록 캐시 무효화 → 자동 refetch
      queryClient.invalidateQueries({ queryKey: ['orders'] });
    },
  });
}
```

### 낙관적 업데이트

사용자 경험을 위해 서버 응답 전에 UI를 먼저 업데이트한다.

```tsx
function useToggleFavorite() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (productId: string) => toggleFavoriteAPI(productId),
    onMutate: async (productId) => {
      await queryClient.cancelQueries({ queryKey: ['products'] });
      const previous = queryClient.getQueryData(['products']);

      // 캐시가 비어 있으면 old는 undefined다. ?.가 없으면 여기서 예외가 나 요청이 나가지 않는다
      queryClient.setQueryData(['products'], (old: Product[] | undefined) =>
        old?.map(p =>
          p.id === productId ? { ...p, isFavorite: !p.isFavorite } : p
        )
      );

      return { previous };
    },
    onError: (_err, _id, context) => {
      queryClient.setQueryData(['products'], context?.previous);
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['products'] });
    },
  });
}
```

***

## 4. URL 상태

필터, 페이지네이션, 정렬 등 **공유 가능하고 북마크 가능해야 하는 상태**는 URL에 둔다.

### URL 상태 vs `useState` 판단 기준

| 상태 종류 | 선택 |
|---|---|
| 필터, 검색, 정렬, 페이지네이션, 탭 선택 | **URL 상태** — 링크로 열어도 같아야 함 |
| 한 화면에서만 여는 모달, 드롭다운, 호버, 임시 UI | `useState` — 일시적이고 공유 불필요 |

URL 상태를 `useState`로 관리하면 새로고침/공유 시 상태가 사라진다. 반대로 일시 UI를 URL에 넣으면 히스토리가 오염된다.

### 추천: `nuqs`

타입 안전한 URL state 훅. 기본값·파서·직렬화를 선언적으로 제공하고 Next.js App Router와 자연스럽게 결합한다.

**v2부터 `NuqsAdapter`가 필수다.** 없으면 훅이 에러를 던진다. 어댑터 경로는 프레임워크마다 다르다([Adapters](https://nuqs.dev/docs/adapters)).

```tsx
// app/layout.tsx
import { NuqsAdapter } from 'nuqs/adapters/next/app';

<body>
  <NuqsAdapter>{children}</NuqsAdapter>
</body>
```

```tsx
import { parseAsInteger, useQueryState } from 'nuqs';

function ProductList() {
  const [category, setCategory] = useQueryState('category');
  const [sort, setSort] = useQueryState('sort', { defaultValue: 'newest' });
  const [page, setPage] = useQueryState('page', parseAsInteger.withDefault(1));
  // URL: /products?category=shoes&sort=newest&page=2
}
```

### `nuqs` 없이 — Next.js App Router 기본 API로 구현

라이브러리 추가를 피할 때는 `useSearchParams` + `useRouter`로 직접 훅을 만든다. 정적 페이지에서는 이 훅을 쓰는 컴포넌트를 `<Suspense>`로 감싼다. 감싸지 않으면 `next build`가 실패한다([Next.js · useSearchParams](https://nextjs.org/docs/app/api-reference/functions/use-search-params)).

```tsx
'use client';

import { useSearchParams, useRouter, usePathname } from 'next/navigation';

function useUrlState<T extends Record<string, string>>(defaults: T) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const state = Object.fromEntries(
    Object.entries(defaults).map(([key, defaultValue]) => [
      key,
      searchParams.get(key) ?? defaultValue,
    ])
  ) as T;

  const setState = (updates: Partial<T>) => {
    const params = new URLSearchParams(searchParams.toString());
    Object.entries(updates).forEach(([key, value]) => {
      if (value === defaults[key as keyof T]) {
        params.delete(key);
      } else {
        params.set(key, value as string);
      }
    });
    router.push(`${pathname}?${params.toString()}`);
  };

  return [state, setState] as const;
}

// 사용
function OrderListPage() {
  const [filters, setFilters] = useUrlState({
    status: 'all',
    page: '1',
    sort: 'createdAt',
  });

  // filters.status, filters.page 사용
  // setFilters({ page: '2' }) → URL 업데이트
}
```

***

## 5. 선언적 상태 전이

상태 전이를 명시적으로 정의하여 예측 가능성을 높인다.

```tsx
// useReducer로 복잡한 상태 전이 관리
type OrderState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'confirming'; order: Order }
  | { status: 'processing'; order: Order }
  | { status: 'completed'; order: Order; receipt: Receipt }
  | { status: 'error'; error: Error };

type OrderAction =
  | { type: 'SUBMIT' }
  | { type: 'CONFIRM'; order: Order }
  | { type: 'PROCESS' }
  | { type: 'COMPLETE'; receipt: Receipt }
  | { type: 'FAIL'; error: Error }
  | { type: 'RESET' };

function orderReducer(state: OrderState, action: OrderAction): OrderState {
  switch (action.type) {
    case 'SUBMIT':
      return { status: 'loading' };
    case 'CONFIRM':
      return { status: 'confirming', order: action.order };
    case 'PROCESS':
      if (state.status !== 'confirming') return state;
      return { status: 'processing', order: state.order };
    case 'COMPLETE':
      if (state.status !== 'processing') return state;
      return { status: 'completed', order: state.order, receipt: action.receipt };
    case 'FAIL':
      return { status: 'error', error: action.error };
    case 'RESET':
      return { status: 'idle' };
    default:
      return state;
  }
}
```

이 패턴의 장점:

* **타입 안전**: 없는 액션과, 현재 상태에 없는 데이터를 쓰는 전이를 컴파일 타임에 잡아줌. 지금 상태에 맞지 않는 액션을 dispatch하는 것은 못 잡으므로 reducer의 `status` 가드가 런타임에 무시하게 한다
* **예측 가능**: 어떤 상태에서 어떤 액션이 가능한지 명확
* **디버깅 용이**: 상태 전이 로그로 문제 추적 가능

***

## 6. 안티패턴

```tsx
// ❌ 서버 데이터를 Zustand에 저장
const useStore = create((set) => ({
  orders: [],
  fetchOrders: async () => {
    const data = await fetchOrders();
    set({ orders: data }); // TanStack Query를 쓰세요!
  },
}));

// ❌ 모든 상태를 전역으로
const useStore = create((set) => ({
  isDropdownOpen: false, // 이건 로컬 useState로 충분
  searchQuery: '',       // 이건 URL 상태로
  orders: [],            // 이건 TanStack Query로
}));

// ❌ derived state를 별도 상태로 관리
const [items, setItems] = useState([]);
const [filteredItems, setFilteredItems] = useState([]); // items에서 파생 가능!

// ✅ derived state는 계산으로
const filteredItems = useMemo(
  () => items.filter(item => item.status === filter),
  [items, filter],
);

// → useEffect 최소화에 대한 상세 가이드: react-effects.md 참조
```

***

## Server Actions 패턴 (Next.js App Router)

> 참고: [async-patterns.md](async-patterns.md)의 fetch 기반 API 클라이언트도 함께 참조

Server Actions는 폼 제출, 간단한 mutation에 적합. `useActionState`로 서버 응답 상태를 관리한다.

```tsx
// actions/create-brand.ts
'use server';

import { z } from 'zod';
import { auth } from '@/lib/auth';
import type { ActionResult } from '@/lib/action-result'; // 정의: forms.md §5.1

const schema = z.object({
  name: z.string().min(1, '브랜드명을 입력하세요'),
  domain: z.url('올바른 URL을 입력하세요'),
});

export async function createBrand(
  _prev: ActionResult<void> | null,
  formData: FormData,
): Promise<ActionResult<void>> {
  // Server Action은 직접 POST로도 호출된다. 폼을 숨겨도 여기서 다시 확인한다 (forms.md §5.3)
  const session = await auth();
  if (!session?.user) {
    return { success: false, errors: { _form: ['로그인이 필요합니다'] } };
  }
  if (session.user.role !== 'admin') {
    return { success: false, errors: { _form: ['권한이 없습니다'] } };
  }

  const raw = {
    name: String(formData.get('name') ?? ''),
    domain: String(formData.get('domain') ?? ''),
  };
  const parsed = schema.safeParse(raw);

  if (!parsed.success) {
    // values: React 19가 action 후 비제어 입력을 비우므로 입력값을 돌려준다 (forms.md §5.2)
    return { success: false, errors: z.flattenError(parsed.error).fieldErrors, values: raw };
  }

  // DB 저장 로직
  return { success: true, data: undefined };
}
```

```tsx
// components/CreateBrandForm.tsx
'use client';

import { useActionState } from 'react';
import { createBrand } from '@/actions/create-brand';

export function CreateBrandForm() {
  const [state, action, isPending] = useActionState(createBrand, null);
  const failed = state?.success === false ? state : null;

  return (
    <form action={action}>
      {failed?.errors._form && <p role="alert" className="text-destructive">{failed.errors._form[0]}</p>}
      <input name="name" defaultValue={failed?.values?.name} />
      {failed?.errors.name && <p className="text-destructive">{failed.errors.name[0]}</p>}
      <input name="domain" defaultValue={failed?.values?.domain} />
      {failed?.errors.domain && <p className="text-destructive">{failed.errors.domain[0]}</p>}
      <button disabled={isPending}>
        {isPending ? '생성 중...' : '브랜드 생성'}
      </button>
    </form>
  );
}
```

> 📎 출처: [Next.js 데이터 보안 가이드 · Authentication and authorization](https://nextjs.org/docs/app/guides/data-security#authentication-and-authorization)

**선택 기준:**

* **Server Actions**: 폼 제출, 단순 mutation, progressive enhancement 필요 시
* **TanStack Query mutation**: 복잡한 낙관적 업데이트, 캐시 무효화, 에러 재시도 필요 시

***

> 📎 관련: [async-patterns.md](async-patterns.md) · [code-quality.md](code-quality.md) · [state-colocation.md](state-colocation.md)
