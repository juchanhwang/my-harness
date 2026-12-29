# Async Patterns

> 토스 스타일의 선언적 비동기 처리 패턴. React Query + Suspense + Error Boundary를 중심으로 한 3-Layer 에러 처리 아키텍처.

## 목차

1. [1. 3-Layer 에러 처리 아키텍처](#1-3-layer-에러-처리-아키텍처) — Axios Interceptor / React Query / Error Boundary
2. [2. Suspense 선언적 로딩 패턴](#2-suspense-선언적-로딩-패턴) — 중첩 Suspense, 섹션별 독립 로딩
3. [3. Mutation 에러 처리](#3-mutation-에러-처리) — Toast/Alert 기반
4. [4. Error Boundary 세분화 전략](#4-error-boundary-세분화-전략) — 배치 원칙, 재시도 fallback
5. [5. 서버 컴포넌트 데이터 패칭](#5-서버-컴포넌트-데이터-패칭) — fetch + Promise.all 병렬화, `useSuspenseQuery`가 쓸 데이터 미리 채우기
6. [6. Infinite Query / Prefetching](#6-infinite-query--prefetching)
7. [7. 캐싱 전략 — staleTime 기준](#7-캐싱-전략--staletime-기준)
8. [8. 비동기 패턴 결정 가이드](#8-비동기-패턴-결정-가이드)
9. [9. React Query 설정 가이드](#9-react-query-설정-가이드) — defaultOptions, Query Key 컨벤션

***

## 1. 3-Layer 에러 처리 아키텍처

비동기 에러를 세 단계에서 처리한다. 각 레이어는 명확한 책임을 가진다.

### Layer 1: Axios Interceptor — 네트워크/인증 레벨

API 클라이언트 수준에서 공통 에러를 처리한다. 인증 만료, 네트워크 오류 등 모든 API 호출에 공통인 에러를 여기서 잡는다.

```tsx
// lib/api-client.ts
import axios from 'axios';
import { ApiError } from './api-error'; // 정의: error-handling.md §1
import { reportError } from './report-error'; // 정의: error-handling.md §3. 빠뜨리면 브라우저 전역 함수가 불려 타입 검사로 못 잡는다

const apiClient = axios.create({
  baseURL: process.env.NEXT_PUBLIC_API_URL,
  timeout: 10000,
});

// 동시에 401을 받은 요청들이 갱신 한 번을 함께 기다리게 한다
let refreshing: Promise<void> | null = null;

function refreshOnce() {
  // refreshToken()은 apiClient가 아닌 기본 axios·fetch로 요청한다.
  // apiClient를 쓰면 갱신 요청의 401도 이 인터셉터로 들어와 서로 기다리며 멈춘다.
  refreshing ??= refreshToken().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

// 응답을 받은 실패만 ApiError로 바꾼다. 네트워크 오류·취소는 상태 코드가 없어 그대로 전파한다
function toApiError(error: unknown) {
  if (!axios.isAxiosError(error) || !error.response) return error;
  const { status, data } = error.response;
  return new ApiError(status, data?.code ?? 'UNKNOWN', error.message);
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const { response, config } = error;

    // 401: 인증 만료 → 토큰 갱신 후 한 번만 재시도
    // _retry가 없으면 갱신 후에도 401일 때 갱신·재시도가 끝없이 반복된다
    // 서버에서는 갱신하지 않는다. refreshing은 모듈 변수라 여러 사용자의 요청이 갱신 하나를 함께 기다린다
    if (typeof window !== 'undefined' && response?.status === 401 && !config._retry) {
      config._retry = true;
      try {
        await refreshOnce();
        return apiClient(config); // 원래 요청 재시도
      } catch {
        redirectToLogin();
        return Promise.reject(toApiError(error));
      }
    }

    // 500: 서버 에러 → 공통 에러 리포팅
    if (response?.status && response.status >= 500) {
      reportError(error);
    }

    // 나머지 에러는 상위 레이어로 전파
    return Promise.reject(toApiError(error));
  }
);

export default apiClient;
```

**토큰 갱신은 브라우저에서만 한다.** 서버에서는 `refreshing`을 여러 사용자의 요청이 공유해, 다른 사용자의 갱신을 기다린 요청은 자기 토큰을 갱신하지 못하고 실패한다. 서버 컴포넌트 렌더링 중에는 갱신한 쿠키를 브라우저에 저장할 수도 없다. 서버에서 쓸 데이터는 §5처럼 가져온다.

> 📎 출처: [axios · Token refresh](https://axios.rest/pages/advanced/authentication.html#token-refresh) — `_retry` 표시와 갱신 중복 방지

#### fetch 기반 대안 (Next.js App Router)

Next.js App Router를 사용하는 경우, Axios 대신 `fetch` 래퍼를 사용할 수 있다.

```tsx
// lib/api-client.ts
import { ApiError } from './api-error'; // 정의: error-handling.md §1
import { reportError } from './report-error'; // 정의: error-handling.md §3. 빠뜨리면 브라우저 전역 함수가 불려 타입 검사로 못 잡는다

const API_BASE = process.env.NEXT_PUBLIC_API_URL;

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  // init.headers는 객체·배열·Headers 인스턴스일 수 있다. 스프레드로 합치면 Headers 인스턴스의 값이 사라진다
  const headers = new Headers(init?.headers);
  // FormData는 브라우저가 boundary를 넣은 Content-Type을 스스로 정하므로 지정하지 않는다
  if (!headers.has('Content-Type') && !(init?.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });

  if (!res.ok) {
    const body = await res.json().catch(() => null); // 에러 본문이 없거나 JSON이 아닐 수 있다
    const error = new ApiError(res.status, body?.code ?? 'UNKNOWN', `API error: ${res.status}`);

    if (res.status === 401) redirectToLogin();
    if (res.status >= 500) reportError(error);
    throw error;
  }

  // 204는 본문이 없어 res.json()이 예외를 던진다. 호출하는 쪽은 apiFetch<void>로 쓴다
  if (res.status === 204) return undefined as T;

  return res.json();
}

export { apiFetch };
```

> **선택 기준**: Axios는 interceptor/cancel이 내장이고, 재시도는 [인터셉터로 직접 구현](https://axios.rest/pages/advanced/retry.html)한다. fetch는 Next.js 캐싱(`next: { revalidate }`)과 자연스럽게 통합. 프로젝트 스택에 맞춰 선택한다.

### Layer 2: React Query — 데이터 패칭 레벨

React Query가 에러 상태를 관리하고, `throwOnError` 옵션으로 Error Boundary에 에러를 위임한다.

```tsx
// hooks/useOrders.ts
import { useSuspenseQuery } from '@tanstack/react-query';

export function useOrders() {
  return useSuspenseQuery({
    queryKey: ['orders'],
    queryFn: () => apiClient.get('/orders').then(res => res.data),
    staleTime: 30_000,
  });
}
```

`useSuspenseQuery`는 자동으로:

* 로딩 중 → Suspense fallback 트리거
* 에러 발생 → 가장 가까운 Error Boundary로 에러 throw

### Layer 3: UI — Error Boundary + Toast

사용자에게 에러를 보여주는 레이어. Error Boundary는 페이지/섹션 단위 에러를, Toast는 액션(mutation) 에러를 처리한다.

> **⚠️ 먼저 선택지를 확인하라.** 아래 클래스 구현은 **Next.js App Router 외부**(순수 React SPA, 섹션 단위 미세 제어) 또는 학습용 참고를 위한 것이다. 실무에서는 다음을 우선 사용한다:
>
> 1. **Next.js App Router** → `app/error.tsx` / `app/global-error.tsx` 파일 컨벤션. 라우트 세그먼트 자동 경계. 다시 시도는 `retry()`를 쓴다(다시 가져와서 렌더). `reset()`은 다시 가져오지 않고 에러 상태만 지운다. `retry`는 Next.js 16.3부터 정식이다. **TanStack Query 에러는 `retry()`만으로 복구되지 않는다.** `useQueryErrorResetBoundary()`가 주는 Query의 `reset()`을 먼저 부르고 `retry()`를 부른다. (→ [`error-handling.md`](vendor/vercel/nextjs/references/error-handling.md) 참조)
> 2. **세그먼트 내부 섹션 경계가 필요한 경우** → [`react-error-boundary`](https://github.com/bvaughn/react-error-boundary) 라이브러리. `<ErrorBoundary>` + `useErrorBoundary()` 훅 제공, `fallbackRender`/`onReset`/`resetKeys` 등 기본 내장. 쿼리 에러를 다시 시도하려면 `onReset`에 Query의 `reset`을 넘긴다(§2 예제).
> 3. **위 두 가지로 해결 안 되는 특수 요구**(예: 커스텀 에러 타입 분기, 외부 로거 강제 주입) → 아래 클래스 구현 참고.

```tsx
// components/ErrorBoundary.tsx — 순수 React 또는 특수 케이스용 참고 구현
'use client';

import { Component, type ReactNode } from 'react';

interface Props {
  fallback: ReactNode | ((error: Error, reset: () => void) => ReactNode);
  children: ReactNode;
  onReset?: () => void; // 다시 렌더링하기 직전에 부른다. 쿼리 에러는 여기에 Query의 reset을 연결한다
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  reset = () => {
    this.props.onReset?.();
    this.setState({ error: null });
  };

  render() {
    if (this.state.error) {
      const { fallback } = this.props;
      return typeof fallback === 'function'
        ? fallback(this.state.error, this.reset)
        : fallback;
    }
    return this.props.children;
  }
}
```

***

## 2. Suspense 선언적 로딩 패턴

로딩 상태를 명령형(if/else)이 아닌 **선언적(Suspense)**으로 처리한다.

### 기본 패턴

```tsx
// ❌ 명령형 로딩 처리
function OrderList() {
  const { data, isLoading, error } = useQuery({ queryKey: ['orders'], queryFn: fetchOrders });

  if (isLoading) return <Skeleton />;
  if (error) return <ErrorMessage error={error} />;
  if (!data) return null;

  return <OrderTable orders={data} />;
}

// ✅ 선언적 로딩 처리
function OrderPage() {
  // onReset에 연결하지 않으면 Query가 저장된 에러를 다시 던져, 다시 시도를 눌러도 요청이 나가지 않는다
  const { reset } = useQueryErrorResetBoundary();

  return (
    <ErrorBoundary
      onReset={reset}
      fallback={(error, retry) => <ErrorFallback error={error} onRetry={retry} />}
    >
      <Suspense fallback={<OrderSkeleton />}>
        <OrderList />
      </Suspense>
    </ErrorBoundary>
  );
}

function OrderList() {
  const { data: orders } = useSuspenseQuery({
    queryKey: ['orders'],
    queryFn: fetchOrders,
  });

  // data는 항상 존재 — undefined 체크 불필요
  return <OrderTable orders={orders} />;
}
```

> 📎 출처: [TanStack Query · Resetting Error Boundaries](https://tanstack.com/query/latest/docs/framework/react/guides/suspense#resetting-error-boundaries)

### Suspense의 장점

1. **컴포넌트가 "성공 케이스"에만 집중** — 로딩/에러 처리를 상위로 위임
2. **data가 항상 존재** — `useSuspenseQuery`는 undefined를 반환하지 않음
3. **세분화된 로딩 경험** — Suspense 바운더리를 원하는 곳에 배치
4. **Streaming SSR 호환** — 단, Next.js App Router에서는 서버 컴포넌트가 쿼리를 미리 채워야 한다([§5](#5-서버-컴포넌트-데이터-패칭)). 채우지 않으면 첫 화면에서 같은 요청이 서버와 브라우저에서 한 번씩 나가고, 두 결과가 다르면 hydration 에러가 난다

### 중첩 Suspense 패턴

```tsx
function DashboardPage() {
  return (
    <ErrorBoundary fallback={<PageErrorFallback />}>
      {/* 전체 페이지 레이아웃은 즉시 렌더링 */}
      <DashboardLayout>
        {/* 각 섹션이 독립적으로 로딩 */}
        <Suspense fallback={<StatsSkeleton />}>
          <StatsSection />
        </Suspense>
        <Suspense fallback={<ChartSkeleton />}>
          <ChartSection />
        </Suspense>
        <Suspense fallback={<TableSkeleton />}>
          <RecentOrdersSection />
        </Suspense>
      </DashboardLayout>
    </ErrorBoundary>
  );
}
```

***

## 3. Mutation 에러 처리

데이터 변경(mutation)의 에러는 Error Boundary가 아닌 **Toast/Alert**로 처리한다. 페이지 전체를 에러 상태로 만들 필요가 없기 때문.

```tsx
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

function useCreateOrder() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: CreateOrderPayload) =>
      apiClient.post('/orders', payload).then(res => res.data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      toast.success('주문이 생성되었습니다.');
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        toast.error('이미 처리된 주문입니다.');
      } else {
        toast.error('주문 생성에 실패했습니다. 다시 시도해주세요.');
      }
    },
  });
}
```

***

## 4. Error Boundary 세분화 전략

에러 바운더리를 **어디에 배치하느냐**가 UX를 결정한다.

```
App (최상위 Error Boundary — 앱 크래시 방지)
└── Page (페이지 Error Boundary — 페이지 단위 에러)
    ├── Section A (섹션 Error Boundary — 독립 섹션)
    ├── Section B
    └── Section C
```

**원칙:**

* **독립적으로 로딩/실패할 수 있는 섹션**에는 별도 Error Boundary
* **사용자의 다른 작업을 방해하지 않도록** 에러 범위를 최소화
* **재시도 가능한 Error Fallback** 제공 — 쿼리 에러는 `useQueryErrorResetBoundary`의 `reset`을 `onReset`에 연결해야 다시 요청한다(§2)

```tsx
function ErrorFallback({ error, onRetry }: { error: Error; onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center gap-4 p-8">
      <p className="text-muted-foreground">데이터를 불러오는 데 실패했습니다.</p>
      <button onClick={onRetry} className="btn-primary">
        다시 시도
      </button>
    </div>
  );
}
```

***

## 5. 서버 컴포넌트 데이터 패칭

서버 컴포넌트가 직접 그릴 데이터는 TanStack Query 없이 **`fetch`나 ORM·DB로 바로 가져온다**. Next.js `fetch`는 캐싱(`next: { revalidate }`)과 자연스럽게 통합된다.

```tsx
// ✅ 병렬 페칭 — 순차 fetch(waterfall) 금지
async function DashboardPage() {
  const [stats, users, orders] = await Promise.all([
    fetchStats(),
    fetchUsers(),
    fetchOrders(),
  ]);
  return <DashboardView stats={stats} users={users} orders={orders} />;
}
```

클라이언트 컴포넌트의 `useSuspenseQuery`가 쓸 데이터는 서버 컴포넌트에서 미리 채워 `HydrationBoundary`로 넘긴다.

```tsx
// app/orders/orders-options.ts — 서버와 클라이언트가 함께 쓰므로 'use client'를 붙이지 않는다
import { queryOptions } from '@tanstack/react-query';

export const ordersOptions = () => queryOptions({ queryKey: ['orders'], queryFn: fetchOrders });
```

```tsx
// app/orders/page.tsx — 서버 컴포넌트
import { dehydrate, HydrationBoundary, noop } from '@tanstack/react-query';
import { getQueryClient } from '../get-query-client'; // 정의: §9
import { OrderPage } from './order-page'; // 'use client'. 안에서 useSuspenseQuery(ordersOptions())를 쓴다
import { ordersOptions } from './orders-options';

export default async function Page() {
  const queryClient = getQueryClient();
  await queryClient.query(ordersOptions()).catch(noop); // 실패하면 클라이언트 컴포넌트가 다시 요청한다

  return (
    <HydrationBoundary state={dehydrate(queryClient)}>
      <OrderPage />
    </HydrationBoundary>
  );
}
```

- **`await` 없이 스트리밍하려면** `QueryClient`의 `dehydrate.shouldDehydrateQuery`가 `pending` 쿼리도 포함하게 한다. 기본값은 성공한 쿼리만 넘긴다.
- **`queryClient.query()`가 없는 버전**: `await queryClient.prefetchQuery(ordersOptions())`로 쓴다.
- **로그인 쿠키가 필요한 API**: 서버의 요청에는 브라우저 쿠키가 자동으로 붙지 않는다. 넘기지 않으면 401이 나고, `.catch(noop)` 때문에 실패가 드러나지 않은 채 브라우저가 다시 요청한다. [`headers()`](https://nextjs.org/docs/app/api-reference/functions/headers)로 `cookie` 헤더를 읽어 우리 API에만 넘긴다. `cookies().toString()`은 값을 다시 URL 인코딩해 `+`·`/`·`=`가 든 토큰이 달라진다.

```tsx
const cookie = (await headers()).get('cookie') ?? ''; // import { headers } from 'next/headers'
await queryClient
  .query({ ...ordersOptions(), queryFn: () => apiFetch<Order[]>('/orders', { headers: { cookie } }) })
  .catch(noop);
```

> 📎 출처: [TanStack Query · Advanced SSR](https://tanstack.com/query/latest/docs/framework/react/guides/advanced-ssr) · [Next.js · Fetching Data](https://nextjs.org/docs/app/getting-started/fetching-data)

***

## 6. Infinite Query / Prefetching

### Infinite Query (무한 스크롤)

```tsx
function useInfiniteUsers() {
  return useInfiniteQuery({
    queryKey: ['users', 'infinite'],
    queryFn: ({ pageParam }) => fetchUsers({ cursor: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) => lastPage.nextCursor,
  });
}
```

### Prefetching (hover 시)

```tsx
import { noop } from '@tanstack/react-query';

<Link
  href={`/users/${user.id}`}
  onMouseEnter={() => {
    void queryClient
      .query({
        queryKey: ['user', user.id],
        queryFn: () => fetchUser(user.id),
      })
      .catch(noop); // 실패해도 이동한 화면의 쿼리가 다시 요청한다
  }}
>
  {user.name}
</Link>
```

`prefetchQuery`는 deprecated다. `queryClient.query()`가 없는 버전에서만 쓴다.

> 📎 출처: [TanStack Query · Prefetching](https://tanstack.com/query/latest/docs/framework/react/guides/prefetching)

***

## 7. 캐싱 전략 — staleTime 기준

| 데이터 유형 | staleTime | 이유 |
|---|---|---|
| 설정/메타데이터 | 30분 | 거의 불변 |
| 사용자 프로필 | 5분 | 자주 안 바뀜 |
| 대시보드 지표 | 1분 | 거의 실시간 |
| 검색 결과 | 0 (즉시 stale) | 매번 최신 필요 |

***

## 8. 비동기 패턴 결정 가이드

| 상황                | 패턴                               |
| ----------------- | -------------------------------- |
| 페이지 초기 데이터 로딩     | `useSuspenseQuery` + Suspense (Next.js는 서버에서 미리 채운다, §5) |
| 여러 독립 섹션 로딩       | 중첩 Suspense (각 섹션별)              |
| 사용자 액션 (생성/수정/삭제) | `useMutation` + Toast            |
| 폼 제출              | `useMutation` + 인라인 에러           |
| 무한 스크롤            | `useSuspenseInfiniteQuery`       |
| 실시간 데이터           | `useQuery` + refetchInterval     |
| 낙관적 업데이트          | `useMutation` + optimisticUpdate |

***

## 9. React Query 설정 가이드

SSR을 쓰면 `queryClient`를 파일 최상위에서 만들지 않는다. 서버에서는 모듈이 여러 요청에 재사용되어 **한 사용자의 캐시가 다른 사용자에게 보인다.** 서버는 요청마다 새로 만들고, 브라우저는 하나를 재사용한다. `getQueryClient`는 서버 컴포넌트(§5)와 `Providers`가 함께 쓰므로 `'use client'`가 없는 파일에 둔다. `'use client'` 파일에서 export하면 서버 컴포넌트가 호출할 수 없다.

```tsx
// app/get-query-client.ts
import { environmentManager, QueryClient } from '@tanstack/react-query';

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,        // 30초간 fresh. SSR에서는 0보다 커야 클라이언트가 바로 다시 요청하지 않는다
        retry: environmentManager.isServer() ? 0 : 2, // 브라우저에서 2회 재시도. 서버에서 재시도하면 그만큼 페이지 응답이 늦어진다
        refetchOnWindowFocus: false,
      },
      mutations: {
        retry: 0,                  // mutation은 재시도 안 함
      },
    },
  });
}

let browserQueryClient: QueryClient | undefined;

export function getQueryClient() {
  if (environmentManager.isServer()) return makeQueryClient(); // 서버: 항상 새로 만든다
  browserQueryClient ??= makeQueryClient(); // 브라우저: 첫 렌더링이 suspend돼도 같은 것을 쓴다
  return browserQueryClient;
}
```

```tsx
// app/providers.tsx
'use client';

import { QueryClientProvider } from '@tanstack/react-query';
import { getQueryClient } from './get-query-client';

export function Providers({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={getQueryClient()}>{children}</QueryClientProvider>;
}
```

- **`environmentManager`가 없는 버전**: `isServer`를 import해 `if (isServer)`로 쓴다.
- **`gcTime`**: `defaultOptions`에 유한한 값을 넣지 않는다. 서버에도 적용되어, 응답이 끝난 요청이 그 시간만큼 메모리에 남는다. 브라우저에서만 바꾸려면 `environmentManager.isServer() ? Infinity : <값>`으로 쓴다.
- **SSR이 없는 SPA**: 최상위에서 하나만 만들어도 된다.

> 📎 출처: TanStack Query [Advanced SSR · Initial setup](https://tanstack.com/query/latest/docs/framework/react/guides/advanced-ssr#initial-setup) · [SSR · High memory consumption on server](https://tanstack.com/query/latest/docs/framework/react/guides/ssr#high-memory-consumption-on-server)

### Query Key 컨벤션

```tsx
// 계층적 query key로 invalidation 효율화
const queryKeys = {
  orders: {
    all: ['orders'] as const,
    lists: () => [...queryKeys.orders.all, 'list'] as const,
    list: (filters: OrderFilters) => [...queryKeys.orders.lists(), filters] as const,
    details: () => [...queryKeys.orders.all, 'detail'] as const,
    detail: (id: string) => [...queryKeys.orders.details(), id] as const,
  },
};

// 사용
useQuery({ queryKey: queryKeys.orders.detail(orderId), queryFn: ... });

// 전체 주문 관련 캐시 무효화 (컴포넌트·훅 안에서)
const queryClient = useQueryClient();
queryClient.invalidateQueries({ queryKey: queryKeys.orders.all });
```

***

> 📎 관련: [state-management.md](state-management.md) · [code-quality.md](code-quality.md)
