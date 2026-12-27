# Next.js App Router Testing Patterns

> **이 파일의 스코프**: `vendor/vercel/nextjs/`·`vendor/vercel/next-cache-components/` 문서가 App Router · Server Actions ·
> Cache Components의 **기본 동작과 API**를 설명한다. middleware(`proxy.ts`)는 `architecture.md` §3.3·`security.md` §proxy.ts 런타임에 요약이 있고, 그 밖은 context7(`/vercel/next.js`)로 조회한다.
> 이 파일은 그 위에서 **테스트 방법**에 한정한다.
>
> - ✅ 다룬다: 테스트 전략 매트릭스(async RSC는 E2E, Client는 RTL), `vi.mocked(useRouter)`
>   오버라이드 패턴, Server Actions의 순수 함수 검증, `createMockRequest` 헬퍼,
>   Route Handler의 `Request`/`NextResponse` 직접 생성, Playwright POM.
> - ❌ 다루지 않는다(= `vendor/vercel/` 문서 또는 context7 공식 문서에서 제공):
>   Server Component · Server Actions · middleware의 *기본 동작과 API*,
>   `'use cache'` · `cacheLife` · `cacheTag` · `updateTag`,
>   `useActionState` · `useOptimistic`의 시맨틱.
> - 주제가 겹쳐 보이면 "어떻게 동작하는가"는 vendor 문서·공식 문서, **"어떻게 검증하는가"는 이 파일**로
>   판단한다.

Next.js App Router 환경 특화 테스트 전략과 패턴.

***

## 목차

1. [테스트 전략: 무엇을 어떻게 테스트할 것인가](#테스트-전략-무엇을-어떻게-테스트할-것인가)
2. [next/navigation 모킹](#nextnavigation-모킹) — 글로벌 setup은 vitest-setup SSOT, 개별 오버라이드 패턴
3. [Server Component 테스트](#server-component-테스트)
4. [Server Actions 테스트](#server-actions-테스트)
5. [Proxy 테스트](#proxy-테스트)
6. [next/image, next/link 처리](#nextimage-nextlink-처리)
7. [Route Handler 테스트](#route-handler-테스트)
8. [Playwright E2E 패턴](#playwright-e2e-패턴)

***

## 테스트 전략: 무엇을 어떻게 테스트할 것인가

| 대상 | 테스트 방식 | 이유 |
|------|-------------|------|
| **Server Component** | E2E (Playwright) | async 컴포넌트는 Vitest가 지원하지 않는다. 동기 컴포넌트는 RTL로 단위 테스트할 수 있다 |
| **Client Component** | RTL + Vitest | 브라우저 환경 시뮬레이션으로 충분 |
| **Server Actions** | Unit Test (Vitest) | 순수 함수처럼 입력/출력 검증 |
| **Route Handler** | Unit Test (Vitest) | Request/Response 직접 생성하여 테스트 |
| **Middleware** | Unit Test + E2E | 단순 로직은 Unit, 리다이렉트/리라이트는 E2E |
| **페이지 라우팅** | E2E (Playwright) | 실제 브라우저에서만 확인 가능 |
| **데이터 패칭** | MSW + RTL 또는 E2E | Client fetch는 MSW, Server fetch는 E2E |

> **핵심**: async Server Component의 렌더링 결과와 데이터 패칭은 **E2E로 커버**하는 것이 가장 실용적이다. 억지로 RTL 테스트를 작성하면 환경 설정에 더 많은 시간을 쏟게 된다.

***

## next/navigation 모킹

App Router의 `useRouter`, `usePathname`, `useSearchParams`를 사용하는 Client Component 테스트 시 필수.

### next/navigation 전역 모킹

`vi.mock('next/navigation')` 전역 setup은 `testing-vitest-setup.md` §vitest.setup.ts 참조. 개별 테스트에서 `vi.mocked(useRouter)`로 오버라이드하고, `afterEach`에서 `mockReset()`으로 원복한다.
`clearMocks`는 호출 기록만 지우므로 `mockReturnValue`로 바꾼 값은 같은 파일의 다음 테스트로 샌다. `mockReset()`은 `vi.fn(impl)`로 만든 mock을 `impl`로 되돌린다. — [mockReset](https://vitest.dev/api/mock#mockreset)

### 테스트별 오버라이드

```tsx
import { ReadonlyURLSearchParams, useRouter, usePathname, useSearchParams } from 'next/navigation';

describe('Navigation', () => {
  afterEach(() => {
    vi.mocked(useRouter).mockReset();
    vi.mocked(usePathname).mockReset();
    vi.mocked(useSearchParams).mockReset();
  });

  it('검색어를 입력하면 쿼리 파라미터가 업데이트된다', async () => {
    const pushMock = vi.fn();
    vi.mocked(useRouter).mockReturnValue({
      push: pushMock,
      replace: vi.fn(),
      back: vi.fn(),
      forward: vi.fn(),
      refresh: vi.fn(),
      prefetch: vi.fn(),
    } as unknown as ReturnType<typeof useRouter>); // 실제 타입의 나머지 필드는 생략한다
    vi.mocked(usePathname).mockReturnValue('/search');
    vi.mocked(useSearchParams).mockReturnValue(new ReadonlyURLSearchParams());

    render(<SearchBar />);
    const user = userEvent.setup();

    await user.type(screen.getByRole('searchbox'), 'react');
    await user.click(screen.getByRole('button', { name: '검색' }));

    expect(pushMock).toHaveBeenCalledWith('/search?q=react');
  });
});
```

### 현재 경로에 따른 UI 분기 테스트

```tsx
describe('NavigationMenu', () => {
  afterEach(() => { vi.mocked(usePathname).mockReset(); });

  it('현재 경로의 메뉴 항목이 활성화된다', () => {
    vi.mocked(usePathname).mockReturnValue('/about');

    render(<NavigationMenu />);

    const aboutLink = screen.getByRole('link', { name: '소개' });
    expect(aboutLink).toHaveAttribute('aria-current', 'page');
  });
});
```

> 이 테스트는 `NavigationMenu` 컴포넌트 **단위에서 한 번**이면 충분하다.
> 각 페이지 테스트에서 같은 로직을 반복 검증하지 않는다.

***

## Server Component 테스트

### 원칙: E2E로 커버

async Server Component는 Vitest가 지원하지 않는다. **RTL로 직접 테스트하려고 시도하지 마라.** 동기 Server Component는 RTL로 단위 테스트할 수 있다. — [Next.js Vitest 가이드](https://nextjs.org/docs/app/guides/testing/vitest)

```tsx
// ❌ BAD: async Server Component를 RTL로 테스트 시도
// 최상위 컴포넌트는 await로 풀 수 있어도, 중첩된 async 자식은 렌더되지 않는다
render(await ServerPage({ params: Promise.resolve({ id: '1' }) })); // params는 Next.js 15부터 Promise

// ✅ GOOD: Playwright E2E로 테스트
test('상품 상세 페이지에 상품 정보가 표시된다', async ({ page }) => {
  await page.goto('/products/1');
  await expect(page.getByRole('heading', { name: '상품명' })).toBeVisible();
  await expect(page.getByText('10,000원')).toBeVisible();
});
```

### Server Component 내 로직 분리 테스트

데이터 변환 로직은 순수 함수로 추출하여 Unit Test한다.

```tsx
// utils/formatProduct.ts — 순수 함수로 추출
export function formatProductPrice(price: number): string {
  return `${price.toLocaleString('ko-KR')}원`;
}

// utils/formatProduct.test.ts — Unit Test
describe('formatProductPrice', () => {
  it('숫자를 한국 원화 형식으로 포맷한다', () => {
    expect(formatProductPrice(10000)).toBe('10,000원');
    expect(formatProductPrice(0)).toBe('0원');
    expect(formatProductPrice(1234567)).toBe('1,234,567원');
  });
});
```

***

## Server Actions 테스트

Server Actions는 `"use server"` 지시어가 있는 async 함수. 순수 함수처럼 Unit Test 가능.

```tsx
// actions/createPost.ts
'use server';

import { revalidatePath } from 'next/cache';

export async function createPost(formData: FormData) {
  const title = formData.get('title') as string;
  const content = formData.get('content') as string;

  if (!title?.trim()) {
    return { error: '제목을 입력해주세요' };
  }

  const post = await db.post.create({ data: { title, content } });
  revalidatePath('/posts');
  return { data: post };
}
```

```tsx
// actions/createPost.test.ts
vi.mock('next/cache', () => ({
  revalidatePath: vi.fn(),
}));

describe('createPost', () => {
  it('제목이 비어있으면 에러를 반환한다', async () => {
    const formData = new FormData();
    formData.set('title', '');
    formData.set('content', '내용');

    const result = await createPost(formData);

    expect(result).toEqual({ error: '제목을 입력해주세요' });
  });

  it('유효한 데이터로 게시글을 생성하고 경로를 revalidate한다', async () => {
    const formData = new FormData();
    formData.set('title', '테스트 제목');
    formData.set('content', '테스트 내용');

    const result = await createPost(formData);

    expect(result.data).toMatchObject({ title: '테스트 제목' });
    expect(revalidatePath).toHaveBeenCalledWith('/posts');
  });
});
```

***

## Proxy 테스트

> 📎 Next.js 16에서 파일·export 이름이 `middleware` → `proxy`로 바뀌었다 — [Next.js 16 업그레이드](https://nextjs.org/docs/app/guides/upgrading/version-16)

```tsx
// proxy.ts
import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';

export function proxy(request: NextRequest) {
  const token = request.cookies.get('auth-token');

  if (!token && request.nextUrl.pathname.startsWith('/dashboard')) {
    return NextResponse.redirect(new URL('/login', request.url));
  }

  return NextResponse.next();
}
```

```tsx
// proxy.test.ts
import { proxy } from './proxy';
import { NextRequest } from 'next/server';

function createMockRequest(path: string, cookies?: Record<string, string>) {
  const url = new URL(path, 'http://localhost:3000');
  const request = new NextRequest(url);
  if (cookies) {
    Object.entries(cookies).forEach(([key, value]) => {
      request.cookies.set(key, value);
    });
  }
  return request;
}

describe('proxy', () => {
  it('인증 토큰 없이 /dashboard 접근 시 /login으로 리다이렉트한다', () => {
    const request = createMockRequest('/dashboard');
    const response = proxy(request);

    expect(response.status).toBe(307);
    expect(new URL(response.headers.get('location')!).pathname).toBe('/login');
  });

  it('인증 토큰이 있으면 통과한다', () => {
    const request = createMockRequest('/dashboard', { 'auth-token': 'valid' });
    const response = proxy(request);

    expect(response.status).toBe(200);
  });

  it('공개 경로는 토큰 없이도 통과한다', () => {
    const request = createMockRequest('/about');
    const response = proxy(request);

    expect(response.status).toBe(200);
  });
});
```

***

## next/image, next/link 처리

### next/image — 모킹 불필요

Next.js 16의 `next/image`는 jsdom에서 `<img>`로 렌더된다. 모킹하지 말고 `getByRole('img', { name })`로 조회한다.

### next/link — 별도 테스트 불필요

- **분기가 있는 navigation 로직**은 컴포넌트 단위 테스트로 검증한다 (예: 현재 경로에 따라
  `aria-current`가 붙는지 — `§next/navigation 모킹` 참조).
- **실제 페이지 이동**은 Playwright E2E로 검증한다 — 프레임워크 전체가 엮여야 의미가 있다.

***

## Route Handler 테스트

```tsx
// app/api/users/route.ts
import { NextResponse } from 'next/server';

export async function GET() {
  const users = await db.user.findMany();
  return NextResponse.json(users);
}

export async function POST(request: Request) {
  const body = await request.json();
  const user = await db.user.create({ data: body });
  return NextResponse.json(user, { status: 201 });
}
```

```tsx
// app/api/users/route.test.ts
describe('POST /api/users', () => {
  it('새 사용자를 생성하고 201을 반환한다', async () => {
    const request = new Request('http://localhost/api/users', {
      method: 'POST',
      body: JSON.stringify({ name: '홍길동', email: 'hong@test.com' }),
      headers: { 'Content-Type': 'application/json' },
    });

    const response = await POST(request);
    const data = await response.json();

    expect(response.status).toBe(201);
    expect(data).toMatchObject({ name: '홍길동' });
  });
});
```

***

## Playwright E2E 패턴

### 페이지 네비게이션 테스트

```tsx
import { test, expect } from '@playwright/test';

test.describe('메인 네비게이션', () => {
  test('홈 → 소개 페이지로 이동할 수 있다', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('link', { name: '소개' }).click();

    await expect(page).toHaveURL('/about');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('소개');
  });
});
```

### 인증 플로우 테스트

```tsx
test.describe('로그인 플로우', () => {
  test('유효한 자격 증명으로 로그인하면 대시보드로 이동한다', async ({ page }) => {
    await page.goto('/login');

    await page.getByLabel('이메일').fill('test@example.com');
    await page.getByLabel('비밀번호').fill('password123');
    await page.getByRole('button', { name: '로그인' }).click();

    await expect(page).toHaveURL('/dashboard');
    // getByText는 페이지 제목을 읽어 주는 Next.js route announcer까지 잡을 수 있다
    await expect(page.getByRole('heading', { name: '환영합니다' })).toBeVisible();
  });

  test('잘못된 자격 증명이면 에러 메시지가 표시된다', async ({ page }) => {
    await page.goto('/login');

    await page.getByLabel('이메일').fill('wrong@example.com');
    await page.getByLabel('비밀번호').fill('wrong');
    await page.getByRole('button', { name: '로그인' }).click();

    // App Router의 route announcer도 role="alert"라서, 문구로 좁히지 않으면 2개가 잡혀 실패한다
    await expect(
      page.getByRole('alert').filter({ hasText: '이메일 또는 비밀번호가 잘못되었습니다' }),
    ).toBeVisible();
  });
});
```

### Page Object Model (POM)

반복되는 페이지 조작을 클래스로 추상화한다.

```tsx
// e2e/pages/LoginPage.ts
import { type Page, type Locator, expect } from '@playwright/test';

export class LoginPage {
  readonly page: Page;
  readonly emailInput: Locator;
  readonly passwordInput: Locator;
  readonly submitButton: Locator;

  constructor(page: Page) {
    this.page = page;
    this.emailInput = page.getByLabel('이메일');
    this.passwordInput = page.getByLabel('비밀번호');
    this.submitButton = page.getByRole('button', { name: '로그인' });
  }

  async goto() {
    await this.page.goto('/login');
  }

  async login(email: string, password: string) {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(password);
    await this.submitButton.click();
  }
}

// e2e/tests/login.spec.ts
test('로그인 성공', async ({ page }) => {
  const loginPage = new LoginPage(page);
  await loginPage.goto();
  await loginPage.login('test@example.com', 'password123');

  await expect(page).toHaveURL('/dashboard');
});
```

***

> 관련: [testing.md](testing.md) · [testing-vitest-setup.md](testing-vitest-setup.md) · [testing-msw.md](testing-msw.md)
