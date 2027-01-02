# E2E 테스트 (Playwright)

무엇을 E2E로 둘지와, 통과해도 믿을 수 없는 테스트를 막는 규칙을 다룬다. 프로젝트에 이미 정한 방식이 있으면 그것을 따른다.
요소를 찾는 순서는 [testing.md](testing.md) §6과 같고, CSS 클래스·`nth-child`·XPath는 쓰지 않는다.

## 목차

1. [E2E로 둘 것](#1-e2e로-둘-것)
2. [백엔드 — 실제와 목을 섞지 않는다](#2-백엔드--실제와-목을-섞지-않는다)
3. [데이터와 로그인](#3-데이터와-로그인)
4. [작성 규칙](#4-작성-규칙)
5. [대기와 플레이키 방지](#5-대기와-플레이키-방지)
6. [네트워크 가로채기](#6-네트워크-가로채기)
7. [설정과 CI](#7-설정과-ci)

***

## 1. E2E로 둘 것

**핵심 사용자 여정 몇 개만 둔다.** 더하기 전에 「이 고장을 더 아래 테스트로 잡을 수 있는가」를 묻고, 잡을 수 있으면 아래에 쓴다([testing.md](testing.md) §3.4).

| E2E | 더 아래 테스트 |
|---|---|
| 깨지면 매출·가입·데이터가 멈추는 여정(가입 → 로그인 → 핵심 기능 → 결제) | 입력 검증, 계산, 경우의 수 |
| 여러 페이지·서버·세션이 이어져야 드러나는 고장: 로그인 유지, 권한별 접근, 리다이렉트 | 컴포넌트 하나의 상호작용 |
| async Server Component의 결과, 실제 페이지 이동 | 순수 함수로 뺀 데이터 변환 |
| 실제 레이아웃·스크롤·포커스가 결과를 정하는 동작 | 에러·빈 상태 화면(MSW로 재현) |

- 개수나 비율(70/20/10)을 목표로 삼지 않는다. 여정마다 「깨지면 누가 무엇을 못 하는가」를 적어 고른다.
- 테스트 하나는 사용자 목표 하나다. 여정 안의 단계를 테스트로 쪼개 순서대로 의존시키지 않는다.

## 2. 백엔드 — 실제와 목을 섞지 않는다

| 종류 | 백엔드 | 증명하는 것 |
|---|---|---|
| 핵심 여정 | 실제(로컬·테스트 환경). 결제사처럼 통제할 수 없는 외부 서비스만 샌드박스나 대역 | 배포하면 여정이 된다 |
| 화면 확인용 | `page.route`로 만든 응답 | 이 응답이 오면 화면이 이렇게 된다 |

목으로 통과한 테스트는 서버 계약이 깨져도 통과한다. 파일이나 태그(`@mock`)로 나누고, 핵심 여정이 검증됐다고 보고하지 않는다.

## 3. 데이터와 로그인

- **테스트마다 고유한 데이터로 시작한다.** 시드 데이터를 여러 테스트가 고치면 병렬 실행과 재시도에서 서로 깨뜨린다.
- **Given은 API로 만든다.** UI로 만들면 그 화면의 결함 하나가 관계없는 테스트를 모두 실패시킨다. 확인하려는 행동만 UI로 한다.
- **로그인은 한 번 하고 `storageState`를 재사용한다.** 서버 데이터를 바꾸는 테스트끼리는 계정도 나눈다(워커마다 계정 하나). 로그인 자체를 검증하는 테스트만 UI로 로그인한다. 저장 파일에는 세션이 들어 있으므로 커밋하지 않는다. — [Authentication](https://playwright.dev/docs/auth)

```ts
test('장바구니 상품을 주문하면 주문 내역에 나타난다', async ({ page, request }) => {
  const name = `텀블러-${crypto.randomUUID()}`;                       // 다른 테스트와 겹치지 않는다
  const created = await request.post('/api/cart', { data: { name, price: 12_000 } });
  expect(created.ok()).toBe(true);                                    // 준비가 실패하면 여기서 멈춘다

  await page.goto('/cart');
  await page.getByRole('button', { name: '주문하기' }).click();
  await expect(page.getByRole('heading', { name: '주문 완료' })).toBeVisible();

  await page.goto('/orders');                                         // 화면 안내만 믿지 않고 저장됐는지 본다
  await expect(page.getByRole('listitem').filter({ hasText: name })).toContainText('12,000원');
});
```

## 4. 작성 규칙

- **결과는 사용자가 다시 찾아가는 곳에서 확인한다.** 「완료」 안내만 보면 저장이 실패해도 통과한다.
- **없음은 화면이 뜬 뒤에 단언한다.** `not.toBeVisible()`은 로딩 중에도, 404 화면에서도 통과한다.
- **Page Object는 같은 조작이 여러 파일에서 반복될 때 만든다.** 안에 단언을 넣지 않고 조작과 요소만 둔다. 한 번 쓰는 화면에는 만들지 않는다.
- **Next.js의 route announcer**가 `role="alert"`로 페이지 제목을 읽는다. `getByRole('alert')`는 문구로 좁히고(`.filter({ hasText })`), 제목은 `getByText` 대신 `getByRole('heading')`으로 찾는다.

## 5. 대기와 플레이키 방지

- 고정 대기(`waitForTimeout`)를 쓰지 않는다. 화면 상태를 단언해 기다린다(`await expect(locator).toBeVisible()`).
- 응답을 기다려야 하면 **동작 전에** 걸어 둔다. 동작 뒤에 걸면 이미 지나간 응답을 기다린다.

```ts
const saved = page.waitForResponse((r) => r.url().includes('/api/profile') && r.ok());
await page.getByRole('button', { name: '저장' }).click();
await saved;
```

**재시도로 통과한 테스트는 통과가 아니다.** Playwright는 재시도 끝에 통과하면 `flaky`로 표시하고 exit 0으로 끝낸다. `failOnFlakyTests`를 켜야 CI가 실패한다.

플레이키를 찾으면:
1. trace로 원인을 찾는다(대개 대기, 공유 데이터, 순서 의존). 앱의 경합이면 테스트가 아니라 앱을 고친다.
2. 바로 고칠 수 없으면 `test.fixme`로 격리하고 **담당자와 기한**을 적는다. 기한이 지나면 고치거나 지운다.
3. 고친 뒤 `playwright test --repeat-each=10 <파일>`이 연속으로 통과하는지 확인한다.

## 6. 네트워크 가로채기

에러·지연 화면을 만들 때 쓴다. 요청을 일으키는 동작(`goto`, 클릭) **전에** 등록한다.

```ts
await page.route('**/api/products', (route) => route.fulfill({ status: 500, json: { error: 'down' } }));
await page.goto('/products');
await expect(page.getByText('문제가 발생했습니다')).toBeVisible();
```

- **브라우저가 보낸 요청만 잡는다.** Server Component·Server Action·Route Handler가 서버에서 보내는 요청은 잡지 못하고, 테스트는 실제 서버로 나간다. 그 요청은 테스트용 백엔드로 바꾼다.
- **Service Worker가 처리한 요청도 잡지 못한다.** 브라우저용 MSW를 켠 앱이면 `serviceWorkers: 'block'`을 설정한다. — [Network](https://playwright.dev/docs/network#missing-network-events-and-service-workers)

## 7. 설정과 CI

```ts
// playwright.config.ts
import { defineConfig } from '@playwright/test';

const isCI = !!process.env.CI;

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,       // 원인을 볼 trace를 남기려고 한 번만 다시 돌린다
  failOnFlakyTests: isCI,      // 다시 돌려 통과해도 실패로 끝낸다
  use: { baseURL: 'http://localhost:3000', trace: 'on-first-retry' },
  webServer: {
    command: 'pnpm build && pnpm start', // 개발 서버는 캐시와 동작이 배포본과 다르다
    url: 'http://localhost:3000',
    reuseExistingServer: !isCI,
  },
});
```

PR에서 정한 시간 안에 끝나면 전부 실행한다. 넘으면 먼저 샤딩하고, 그래도 넘을 때만 핵심 여정(`@critical`)을 PR에서, 나머지를 머지 뒤에 돌린다. 브라우저는 하나로 시작하고, 사용자 비율이나 과거 결함이 근거가 될 때 늘린다.

> 출처: [Playwright — Best Practices](https://playwright.dev/docs/best-practices) · [Retries](https://playwright.dev/docs/test-retries) · [`failOnFlakyTests`](https://playwright.dev/docs/api/class-testconfig#test-config-fail-on-flaky-tests) · Google Testing Blog, [Just Say No to More End-to-End Tests](https://testing.googleblog.com/2015/04/just-say-no-to-more-end-to-end-tests.html)
>
> 관련: [testing.md](testing.md) · [testing-nextjs.md](testing-nextjs.md) · [testing-msw.md](testing-msw.md) · [ci-cd.md](ci-cd.md)
