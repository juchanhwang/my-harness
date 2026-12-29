# Monitoring

> 핵심 메시지: **"프로덕션 에러는 사용자가 알려주기 전에 내가 먼저 알아야 한다."**

이 문서는 **에러 추적 + Core Web Vitals 측정 + 알림/로깅**을 다룬다. 사용자 행동 추적과 분석은 [analytics.md](analytics.md), 번들 크기 측정은 [build-optimization.md](build-optimization.md), Next.js SSR 런타임 성능은 [performance-ssr.md](performance-ssr.md), React 렌더링 성능은 [performance-react-rendering.md](performance-react-rendering.md) 참조.

## 목차

- [1. Sentry 에러 추적](#1-sentry-에러-추적) — 설치, 사용자 컨텍스트, 의도적 캡처
- [2. Core Web Vitals 측정](#2-core-web-vitals-측정) — 임계값, Lab vs Field, `useReportWebVitals`, Speed Insights
- [3. 알림 설정](#3-알림-설정) — Sentry 규칙, 임계값 원칙
- [4. 로깅 전략](#4-로깅-전략) — 클라이언트 vs 서버, 로그 레벨
- [❌ 안티패턴](#-안티패턴)

***

## 1. Sentry 에러 추적

### 1.1 설치 및 초기화

```bash
pnpm add @sentry/nextjs
npx @sentry/wizard@latest -i nextjs
```

```ts
// instrumentation-client.ts — 브라우저. 예전 이름은 sentry.client.config.ts
import * as Sentry from '@sentry/nextjs';

Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  tracesSampleRate: process.env.NODE_ENV === 'production' ? 0.1 : 1.0,
  integrations: [Sentry.replayIntegration()], // 없으면 아래 replays* 값은 무시된다
  replaysSessionSampleRate: 0.1,
  replaysOnErrorSampleRate: 1.0,
  environment: process.env.NEXT_PUBLIC_ENV,
});
```

서버는 `sentry.server.config.ts`에서 초기화하고 `instrumentation.ts`가 불러온다. `instrumentation.ts`에는 아래 export도 필요하다. 없으면 Server Component에서 난 에러가 잡히지 않는다.

```ts
export const onRequestError = Sentry.captureRequestError;
```

**`dataCollection`을 서버·클라이언트의 `Sentry.init`에 모두 적는다.** Sentry 11부터 이 옵션을 비우면 사용자 정보·쿠키·요청/응답 본문·DB 쿼리 값·생성형 AI 입출력·큐 작업 인자를 **기본으로 수집한다**(10까지는 서버 쿠키를 빼면 `sendDefaultPii`를 켜야 했다).

```ts
dataCollection: {
  userInfo: false,
  cookies: false,
  httpBodies: [],
  databaseQueryData: false, // 서버
  genAI: { inputs: false, outputs: false },
  queues: false,
},
```

헤더·URL 쿼리 파라미터·GraphQL 변수는 위 설정으로 꺼지지 않는다. 이것까지 제한하려면 v11 마이그레이션 문서의 `preserves the v10 default` 예제를 따른다.

> 📎 출처: [Sentry · Next.js 설정](https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup/) · [v11 마이그레이션](https://github.com/getsentry/sentry-javascript/blob/develop/MIGRATION.md)

### 1.2 사용자 컨텍스트 추가

```ts
// 로그인 시 사용자 ID 설정 (PII 주의)
Sentry.setUser({ id: user.id });

// 추가 컨텍스트
Sentry.setContext('subscription', { plan: user.plan });

// 로그아웃 시
Sentry.setUser(null);
```

**디버깅 맥락을 미리 남긴다.** 에러가 터진 뒤에 "어떤 경로로 왔는지"를 재구성할 수 없으면 재현이 안 된다.

```ts
// Breadcrumb — 사용자 행동 타임라인. 에러 발생 시 자동으로 첨부된다
Sentry.addBreadcrumb({ category: 'ui.click', message: '결제 버튼 클릭', level: 'info' });

// Tag — 버전·실험군·플랫폼으로 필터링. "이 버전에서만?" "이 플래그에서만?"을 즉시 답한다
Sentry.setTag('feature_flag', 'new-recommendation');
Sentry.setTag('app_version', process.env.NEXT_PUBLIC_APP_VERSION ?? 'unknown');
```

> 📎 재현·리포트 절차는 [debugging.md §4](debugging.md)

### 1.3 의도적 에러 캡처

여러 파일에서 보고하면 아래의 `Sentry.captureException` 대신 [error-handling.md §3](error-handling.md#3-에러-모니터링)의 `reportError`를 부른다. 인자는 같다.

```ts
try {
  await riskyOperation();
} catch (error) {
  Sentry.captureException(error, {
    tags: { feature: 'checkout' },
    extra: { orderId },
  });
  throw error; // UI에서도 처리할 수 있도록
}
```

***

## 2. Core Web Vitals 측정

최적화 전에 **반드시 측정**한다. 인용은 web.dev (Google Chrome 팀) 공식 문서를 1차 출처로 한다.

### 2.1 Core Web Vitals 임계값

안정 Core Web Vitals는 **3개**다 — LCP, INP, CLS.

> "Largest Contentful Paint (LCP), Interaction to Next Paint (INP), and Cumulative Layout Shift (CLS)"
>
> "To ensure you're hitting the recommended target for these metrics for most of your users, a good threshold to measure is the **75th percentile** of page loads, segmented across mobile and desktop devices."
>
> — [web.dev · Web Vitals](https://web.dev/articles/vitals)

| 지표 | Good | Needs Improvement | Poor |
|---|---|---|---|
| **LCP** (Largest Contentful Paint) | ≤ **2.5 s** | 2.5 s ~ 4.0 s | > **4.0 s** |
| **INP** (Interaction to Next Paint) | ≤ **200 ms** | 200 ms ~ 500 ms | > **500 ms** |
| **CLS** (Cumulative Layout Shift) | ≤ **0.1** | 0.1 ~ 0.25 | > **0.25** |

출처: [LCP](https://web.dev/articles/lcp) · [INP](https://web.dev/articles/inp) · [CLS](https://web.dev/articles/cls)

`web-vitals` npm 라이브러리 소스에서도 동일하게 정의된다:

```ts
// node_modules/web-vitals/src/onLCP.ts
export const LCPThresholds: MetricRatingThresholds = [2500, 4000];
// node_modules/web-vitals/src/onINP.ts
export const INPThresholds: MetricRatingThresholds = [200, 500];
// node_modules/web-vitals/src/onCLS.ts
export const CLSThresholds: MetricRatingThresholds = [0.1, 0.25];
```

#### INP가 FID를 대체했다 (2024-03-12)

> "INP will officially become a Core Web Vital and replace FID on March 12"
>
> "FID will be removed from Google Search Console as soon as INP becomes a Core Web Vital on March 12."
>
> — [web.dev Blog · INP on March 12](https://web.dev/blog/inp-cwv-march-12)

> "developers will have until September 9, 2024 to transition over to INP."
>
> — [web.dev Blog · INP launch](https://web.dev/blog/inp-cwv-launch)

→ FID를 추적하는 대시보드/알람은 **모두 INP로 교체**해야 한다. `web-vitals`는 v5부터 `onFID`를 export하지 않는다 (`Metric['name']` 유니온은 `'CLS' | 'FCP' | 'INP' | 'LCP' | 'TTFB'`).

### 2.2 Lab Data vs Field Data — 둘 다 필요하다

> "**Lab data** is determined by loading a web page in a controlled environment with a predefined set of network and device conditions."
>
> "**Field data** is determined by monitoring all users who visit a page and measuring a given set of performance metrics for each one of those users' individual experiences."
>
> — [web.dev · Lab vs Field](https://web.dev/articles/lab-and-field-data-differences)

| | Lab (실험실) | Field (현장 / RUM) |
|---|---|---|
| **수집 방식** | 통제된 환경에서 합성 측정 | 실제 사용자 디바이스에서 수집 |
| **재현성** | 동일 조건 → 동일 결과 | 변동 큼 (디바이스/네트워크/입력 다양) |
| **장점** | 디버깅, 회귀 감지, CI 게이트 | 실제 사용자 경험 반영 |
| **단점** | 실제 사용자 분포 미반영 | 디버깅 어려움, 데이터 수집 시간 필요 |
| **대표 도구** | Lighthouse, WebPageTest, PSI Lab | CrUX, Search Console, RUM 솔루션 |

→ **CI 게이트는 Lab**, **제품 결정은 Field**로 한다. INP는 상호작용이 있어야 측정되고, Lab의 CLS는 로드 중에 생긴 이동만 잡으므로 Lab만으로 판단하지 않는다.

### 2.3 Next.js — `useReportWebVitals`로 직접 RUM 구축

Next.js는 `next/web-vitals`에서 `useReportWebVitals` 훅을 제공한다.

> "Since the `useReportWebVitals` hook must be used in a Client Component, create a separate file for the `WebVitals` component with `'use client'` at the top, before any imports. Import this component into the root layout to keep the client boundary limited to this module and its imports."
>
> — [Next.js Docs · useReportWebVitals](https://nextjs.org/docs/app/api-reference/functions/use-report-web-vitals)

```tsx
// app/_components/web-vitals.tsx
'use client'

import { useReportWebVitals } from 'next/web-vitals'
import type { NextWebVitalsMetric } from 'next/app'

// ⚠️ 모듈 레벨 상수로 선언 — 콜백 참조가 매 렌더마다 바뀌면 중복 보고 발생
const logWebVitals = (metric: NextWebVitalsMetric) => {
  const body = JSON.stringify(metric)
  navigator.sendBeacon('/api/vitals', body) ||
    fetch('/api/vitals', { body, method: 'POST', keepalive: true })
}

export function WebVitals() {
  useReportWebVitals(logWebVitals)
  return null
}
```

```tsx
// app/layout.tsx (Server Component)
import { WebVitals } from './_components/web-vitals'

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <WebVitals />
        {children}
      </body>
    </html>
  )
}
```

#### 핵심 함정 — 콜백 참조 안정화

> "New functions passed to `useReportWebVitals` are called with the available metrics up to that point. To prevent reporting duplicated data, ensure that the callback function reference does not change (as shown in the code examples below)."
>
> — [Next.js Docs · useReportWebVitals](https://nextjs.org/docs/app/api-reference/functions/use-report-web-vitals)

→ **인라인 화살표 함수 금지.** 모듈 레벨 상수 또는 `useCallback`(의존성 배열 비움)을 사용한다.

### 2.4 Vercel Speed Insights — Managed 옵션

직접 RUM을 구축하지 않으려면 `@vercel/speed-insights`를 추가한다.

> "Vercel Speed Insights provides you with a detailed view of your website's performance metrics, based on Core Web Vitals, enabling you to make data-driven decisions for optimizing your site."
>
> — [Vercel Docs · Speed Insights](https://vercel.com/docs/speed-insights)

> 📎 **용어 주의**: Vercel은 이 제품을 **"Speed Insights"**로 부르며 "RUM"이라는 약어를 쓰지 않는다. 자체 메트릭은 **"Real Experience Score (RES)"**다. 외부 문서/슬라이드 작성 시 Vercel 제품을 "RUM"으로 표기하지 말고 "Speed Insights"로 표기한다.

```bash
pnpm add @vercel/speed-insights
```

```tsx
// app/layout.tsx — 'use client' 추가 불필요
import { SpeedInsights } from '@vercel/speed-insights/next'

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>
        {children}
        <SpeedInsights />
      </body>
    </html>
  )
}
```

> 📎 `@vercel/speed-insights/next` 엔트리 자체가 내부적으로 `'use client'` + `<Suspense>`로 감싸져 있어, Server Component인 `layout.tsx`에서 직접 import해도 client boundary가 패키지 내부에서 처리된다.
>
> 출처: [vercel/speed-insights · packages/web/src/nextjs/index.tsx](https://github.com/vercel/speed-insights/blob/main/packages/web/src/nextjs/index.tsx)

> "This package does **not** track data in development mode."
>
> — [vercel/speed-insights README](https://github.com/vercel/speed-insights/blob/main/packages/web/README.md)

#### Speed Insights vs Web Analytics

| | Speed Insights | Web Analytics |
|---|---|---|
| **목적** | Core Web Vitals 추적 | 방문자/페이지뷰 추적 |
| **패키지** | `@vercel/speed-insights` | `@vercel/analytics` |
| **데이터** | LCP/INP/CLS + RES | 방문자 수, 경로별 트래픽 |

→ 두 제품은 **상호 배타가 아니다**. 둘 다 같이 쓴다. 사용자 이벤트 추적은 [analytics.md](analytics.md) 참조.

### 2.5 Lab 도구 — 디버깅/CI

| 도구 | 측정 종류 | 용도 |
|---|---|---|
| **Lighthouse** (DevTools / CLI) | Lab only | 로컬 디버깅, CI 게이트 |
| **PageSpeed Insights** | Lab + Field (CrUX) | 배포 후 실 사용자 데이터 확인 |
| **Chrome DevTools · Performance** | Lab | 프로파일링, INP 디버깅 |
| **CrUX (Chrome UX Report)** | Field only | 28일 이동 평균, 페이지(URL)·origin 단위 |
| **React DevTools Profiler** | Lab | 컴포넌트 리렌더 디버깅 |

> Lighthouse 기본 측정은 상호작용 없이 페이지 로드만 보므로 INP를 재지 못한다. INP/CLS의 진짜 값은 **반드시 Field 데이터** (Speed Insights, CrUX, 직접 RUM)로 확인한다.

***

## 3. 알림 설정

### 3.1 Sentry 알림 규칙

| 트리거 | 채널 | 우선순위 |
|---|---|---|
| 새로운 에러 발생 | Slack #alerts-prod | 즉시 |
| 에러 빈도 급증 (5분간 10건+) | Slack + 이메일 | 즉시 |
| 성능 저하 (P95 > 3초) | Slack #alerts-perf | 일간 요약 |
| Crash-free rate < 99% | PagerDuty | 즉시 (호출) |

### 3.2 임계값 설정 원칙

- 너무 낮은 임계값 → 알림 피로 → 무시 → 진짜 문제 놓침
- 너무 높은 임계값 → 사용자가 먼저 발견 → 신뢰 손실
- **첫 주는 보수적으로**, 데이터 쌓이면 조정한다.

***

## 4. 로깅 전략

### 4.1 클라이언트 vs 서버

```ts
// 클라이언트 — Sentry로. §1.1 설정에서 console.error는 breadcrumb으로만 남고 에러 이벤트로 전송되지 않는다
Sentry.captureException(error);

// 서버 — 구조화된 로그
import pino from 'pino';
const logger = pino({
  level: process.env.LOG_LEVEL ?? 'info',
  formatters: {
    level: (label) => ({ level: label }),
  },
});

logger.info({ userId, action: 'login' }, 'User logged in');
logger.error({ err, orderId }, 'Order processing failed');
```

### 4.2 로그 레벨

- **error**: 사용자에게 영향 있는 실패 (반드시 Sentry로도)
- **warn**: 잠재적 문제 (재시도, fallback 사용)
- **info**: 비즈니스 이벤트 (주문 생성, 결제 완료)
- **debug**: 개발 환경에서만

***

## ❌ 안티패턴

- **에러 무시하기** — `catch (e) {}` 또는 `console.error`만 하고 끝.
- **PII 노출** — 이메일, 전화번호를 에러 메시지나 태그에 직접 넣기.
- **모든 환경에서 100% 샘플링** — 비용 폭발. production은 10~20%로.
- **알림만 받고 아무도 안 봄** — 담당자/로테이션을 정하라.
- **`useReportWebVitals` 콜백을 인라인 함수로 전달** — 매 렌더마다 새 참조 → 중복 보고 발생.
- **FID 추적 유지** — 2024-03-12에 INP로 대체됨. 대시보드/알람을 INP로 교체.
- **Lighthouse 점수만 보고 INP가 좋다고 판단** — Lighthouse 기본(페이지 로드) 측정에는 상호작용이 없다. Field 데이터로 확인.
- **개발 모드에서 Speed Insights 검증** — `@vercel/speed-insights`는 dev 모드에서 데이터를 전송하지 않는다.

***

> 📎 관련: [analytics.md](analytics.md) (사용자 행동 추적) · [performance-ssr.md](performance-ssr.md) (Next.js SSR 런타임 성능) · [performance-react-rendering.md](performance-react-rendering.md) (React 렌더링 성능) · [build-optimization.md](build-optimization.md) (번들 크기 측정) · [error-handling.md](error-handling.md)
