# SEO

> 핵심 메시지: **"Metadata API 기본은 [`metadata.md`](vendor/vercel/nextjs/references/metadata.md)가 담당한다. 이 문서는 판단 기준과 Next.js 16 특화 함정만 다룬다."**

Metadata API 사용법(`export const metadata`, `generateMetadata`, 상속/병합 규칙), sitemap/robots 파일 컨벤션, 동적 OG 이미지 기본 사용법은 [`metadata.md`](vendor/vercel/nextjs/references/metadata.md)가 담당한다. 이 문서는 **그 위에서의 판단과 함정**에만 집중한다.

## 목차

- [1. FE SEO 체크리스트](#1-fe-seo-체크리스트) — `metadataBase`, 필수 항목, hreflang
- [2. LCP 이미지 — `priority`는 deprecated (Next.js 16)](#2-lcp-이미지--priority는-deprecated-nextjs-16) — 세 prop의 의미, 권장 패턴
- [3. 동적 OG 이미지 — `opengraph-image.tsx`](#3-동적-og-이미지--opengraph-imagetsx) — 파일 컨벤션, 주요 함정
- [4. 구조화 데이터 (JSON-LD) — 판단 기준](#4-구조화-데이터-json-ld--판단-기준) — 추가 기준, 제한된 타입, schema-dts, 검증
- [5. `generateMetadata` + Cache Components 판단](#5-generatemetadata--cache-components-판단)
- [6. Sitemap 주의](#6-sitemap-주의) — `priority`/`changefreq` 무시, `generateSitemaps` 변경
- [7. 안티패턴](#7-안티패턴)

***

## 1. FE SEO 체크리스트

### 1.1 `metadataBase` — 상대 경로 있으면 필수

`openGraph.images`, `alternates.canonical`, `alternates.languages` 중 **상대 경로를 하나라도** 사용하면 `metadataBase` 설정은 필수다. 누락하면 소셜 이미지가 엉뚱한 기본 origin으로 만들어지고 경고만 나오거나, 다른 URL 필드가 상대 경로로 남는다. **빌드가 막아 주지 않으므로** 직접 확인한다([generateMetadata](https://nextjs.org/docs/app/api-reference/functions/generate-metadata#metadatabase)).

```tsx
// app/layout.tsx
export const metadata: Metadata = {
  metadataBase: new URL(
    process.env.NEXT_PUBLIC_SITE_URL ?? 'https://example.com'
  ),
  // 이하 openGraph.images 등에 상대 경로 사용 가능
}
```

### 1.2 필수 항목

- **title template**: 루트 layout에 `title: { default, template: '%s | 서비스명' }` — 하위 라우트의 `title`에 브랜드 접미사가 자동으로 붙고, 라우트 공지([accessibility.md](accessibility.md))도 이걸로 동작. 같은 세그먼트인 홈(`app/page.tsx`)에는 접미사가 붙지 않으므로 `default`를 쓰거나 전체 제목을 직접 적는다
- **description 길이**: Google에 길이 제한은 없지만 검색 결과에서는 화면 너비에 맞춰 잘린다. 핵심을 앞에 쓴다(120-155자는 경험칙)
- **openGraph.locale**: `ko_KR` 명시. 다국어 사이트면 §1.3 hreflang 병행
- **openGraph.images**: `1200×630` 고정, 각 페이지마다 고유 이미지
- **twitter.card**: `summary_large_image` — 이미지 미설정 시 공유 시 빈 미리보기
- **staging 색인 차단**: 접근 제한(로그인·비밀번호)을 걸거나 `noindex`를 응답한다. robots.txt의 `disallow`는 크롤링만 막아, 다른 곳에서 링크되면 URL이 검색 결과에 나올 수 있다. **`noindex`와 `disallow`를 함께 쓰지 않는다** — 크롤러가 페이지를 읽지 못해 `noindex`가 무효가 된다

```tsx
// next.config.ts
import type { NextConfig } from 'next'
// deploy-env.ts를 만들어 배포 환경 변수로 isStaging을 정한다.
// Vercel은 VERCEL_ENV가 'preview'일 때 true, 다른 곳은 직접 정한 변수를 쓴다
// (import 줄 끝에 주석을 붙이면 Next.js가 이 파일을 찾지 못해 빌드가 실패한다)
import { isStaging } from './deploy-env'

const nextConfig: NextConfig = {
  // headers()는 빌드할 때 평가된다 — staging과 production을 따로 빌드해야 한다
  async headers() {
    if (!isStaging) return []
    return [{ source: '/:path*', headers: [{ key: 'X-Robots-Tag', value: 'noindex' }] }]
  },
}

export default nextConfig
```

```tsx
// app/robots.ts — staging도 막지 않는다. 크롤러가 noindex를 읽어야 한다
import type { MetadataRoute } from 'next'

export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: '*', allow: '/' }, sitemap: 'https://example.com/sitemap.xml' }
}
```

Vercel은 preview 배포에 `noindex` 헤더를 자동으로 붙인다. 단 브랜치에 연결한 커스텀 도메인(`staging.example.com`)에는 붙이지 않으므로 위 설정이 필요하다.

> 📎 출처: [Google robots.txt 소개](https://developers.google.com/search/docs/crawling-indexing/robots/intro) · [Google noindex](https://developers.google.com/search/docs/crawling-indexing/block-indexing) · [Vercel · x-robots-tag](https://vercel.com/docs/headers/response-headers#x-robots-tag)

### 1.3 hreflang (`alternates.languages`)

Google hreflang 가이드의 원칙:

1. **Bidirectional 필수** — A가 B를 가리키면 B도 A를 가리켜야 한다. 누락하면 annotation이 무시될 수 있다
2. **언어는 필수, 지역은 선택** — `en`처럼 ISO 639-1 언어만 써도 되고, `en-GB`처럼 ISO 3166-1 Alpha-2 지역을 붙여도 된다. `UK`처럼 지역만 쓰는 것은 유효하지 않다
3. **`x-default` fallback 권장** — 언어 매칭이 안 될 때 대체 URL 지정

```tsx
export const metadata: Metadata = {
  alternates: {
    canonical: 'https://example.com',
    languages: {
      'en-US': 'https://example.com/en-US',
      'ko-KR': 'https://example.com/ko-KR',
      'x-default': 'https://example.com',
    },
  },
}
```

**next-intl 미들웨어는 hreflang을 `Link` 응답 헤더로 자동 제공한다.** HTML `<link>` 태그로는 나오지 않으므로 응답 헤더에서 확인한다. Metadata API로 직접 넣으려면 routing config에서 `alternateLinks: false`로 끄고, `generateMetadata`에서 locale 리스트를 `alternates.languages`로 변환한다. `localePrefix: 'never'`면 자동 제공이 꺼지므로 직접 넣는다.

> 📎 출처: [Google hreflang](https://developers.google.com/search/docs/specialty/international/localized-versions) · [next-intl · alternateLinks](https://next-intl.dev/docs/routing/configuration#alternate-links)

***

## 2. LCP 이미지 — `priority`는 deprecated (Next.js 16)

**`<Image priority />`는 Next.js 16에서 `@deprecated`다.** Claude의 학습 데이터는 아직 `priority`를 권장하지만, 쓰지 마라. Next.js 16은 `priority`를 `preload`로 대체했고, 더 중요하게는 **`preload`/`loading`/`fetchPriority`가 독립적인 개념**임을 명확히 했다.

### 세 prop의 의미 구분

| Prop | 역할 |
|---|---|
| `loading="eager"` | 뷰포트에 들어오기 전에 로드 시작 (lazy의 반대) |
| `fetchPriority="high"` | 브라우저에 요청 우선순위 힌트 |
| `preload={true}` | `<head>`에 `<link rel="preload">` 삽입 |

### 권장 패턴

```tsx
// ✅ Above-the-fold 이미지 (LCP 후보)
<Image
  src="/hero.jpg"
  width={1200}
  height={600}
  alt="..."
  loading="eager"
  fetchPriority="high"
/>

// ✅ below-the-fold 이미지 — 기본값(lazy)
<Image src="/thumb.jpg" width={400} height={300} alt="..." />

// ❌ Next.js 16에서 deprecated
<Image src="/hero.jpg" priority />
```

**`preload`는 특수 케이스만**이다. Next.js 공식 문서는 대부분 `loading="eager"`를 쓰고, 우선순위도 올려야 하면 `fetchPriority="high"`를 더하라고 한다. `<head>`에 preload 링크가 꼭 필요한 경우에만 `preload={true}`를 쓴다. `preload`는 `fetchPriority`와 함께 쓸 수 있지만, `priority`·`loading="lazy"`와 **동시에 쓰면 런타임 에러**다.

> 📎 출처: [next/image preload](https://nextjs.org/docs/app/api-reference/components/image#preload), [소스 코드](https://github.com/vercel/next.js/blob/v16.5.3/packages/next/src/shared/lib/get-img-props.ts)

***

## 3. 동적 OG 이미지 — `opengraph-image.tsx`

### 파일 컨벤션 권장

Route Handler(`app/api/og/route.tsx`)로 만들어도 동작하지만, **공식 권장은 파일 컨벤션**이다. `app/[segment]/opengraph-image.tsx`를 만들고 기본 함수를 export하면 Next.js가 자동으로 메타데이터에 연결한다.

```tsx
// app/blog/[slug]/opengraph-image.tsx
import { ImageResponse } from 'next/og'

export const alt = 'Blog post OG image'
export const size = { width: 1200, height: 630 }
export const contentType = 'image/png'

export default async function OG({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  const post = await getPost(slug)
  return new ImageResponse(
    (
      <div style={{ display: 'flex', /* ... */ }}>
        {post.title}
      </div>
    ),
    { ...size }
  )
}
```

### 주요 함정

| 함정 | 사실 |
|---|---|
| **import 경로** | `next/og`에서 import한다. `next/server`는 14.0.0 이전 | 
| **런타임** | **Edge runtime 불필요**. Node.js에서도 동작 (`readFile`로 폰트 로드 가능) |
| **번들 크기 제한** | JSX/CSS/폰트/이미지 합쳐 **500KB** |
| **지원 CSS** | Flexbox만. **`display: grid` 동작 안 함** |
| **폰트** | `ttf`, `otf`, `woff` 지원 |
| **캐싱** | `opengraph-image.tsx`는 **기본 캐싱된다**. 동적 평가하려면 Request-time API 또는 dynamic config 사용 |

> 📎 출처: [opengraph-image 컨벤션](https://nextjs.org/docs/app/api-reference/file-conventions/metadata/opengraph-image), [ImageResponse API](https://nextjs.org/docs/app/api-reference/functions/image-response)

***

## 4. 구조화 데이터 (JSON-LD) — 판단 기준

### 언제 추가할 가치가 있는가

Google이 실제로 rich result로 노출하는 타입만 가치 있다. 나머지는 유지보수 비용이 된다.

| 도메인 | 권장 타입 |
|---|---|
| 블로그/뉴스 | `Article`, `BlogPosting`, `NewsArticle` |
| 이커머스 | `Product`, `Offer`, `AggregateRating` |
| 브랜드/조직 | `Organization`, `WebSite` (사이트 이름) |
| 전체 공통 | `BreadcrumbList` — 경로가 의미 있으면 거의 모든 페이지 |

### 주의 — deprecated/제한된 타입

- **`HowTo`**: Google이 2023-09에 rich result 전면 deprecated 발표. **2026 현재 search gallery에 없음.** 새로 추가하지 마라
- **`FAQPage`**: FAQ rich result가 2026-05에 종료됐다. 추가해도 노출되지 않는다
- **sitelinks search box** (`WebSite`의 `SearchAction`): 2024-11에 종료됐다 — [Google Search 업데이트](https://developers.google.com/search/updates)

### schema-dts 권장

[`schema-dts`](https://github.com/google/schema-dts)는 schema.org 타입을 TypeScript로 제공한다. Google 조직 저장소에 있지만 Google 공식 지원 제품은 아니다.

```tsx
import type { Article, WithContext } from 'schema-dts'

const articleLd: WithContext<Article> = {
  '@context': 'https://schema.org',
  '@type': 'Article',
  headline: post.title,
  author: { '@type': 'Person', name: post.author },
  datePublished: post.date,
  image: post.ogImage,
}

// JSON.stringify는 `</script>`를 막지 못한다. `<`를 치환하지 않으면 제목 같은 사용자 입력으로 XSS가 된다
<script
  type="application/ld+json"
  dangerouslySetInnerHTML={{
    __html: JSON.stringify(articleLd).replace(/</g, '\\u003c'),
  }}
/>
```

> 📎 출처: [Next.js · JSON-LD](https://nextjs.org/docs/app/guides/json-ld)

### 검증

- [Google Rich Results Test](https://search.google.com/test/rich-results) — 실제 rich result 노출 여부
- [Schema Markup Validator](https://validator.schema.org/) — schema.org 문법 검증

> 📎 출처: [Google Search Gallery](https://developers.google.com/search/docs/appearance/structured-data/search-gallery), [schema-dts](https://github.com/google/schema-dts)

***

## 5. `generateMetadata` + Cache Components 판단

Cache Components가 활성화된 프로젝트(`cacheComponents: true`)에서 `generateMetadata`의 동작이 다르다.

**규칙:**
1. `generateMetadata`가 런타임 API(`cookies()`, `headers()`, `await params`, 캐시되지 않은 fetch)를 쓰면 **request time으로 deferred**
2. 페이지 나머지는 prerender 가능한데 metadata만 deferred면 **빌드 에러** — 명시적 선택을 강요

**해결 A — 데이터가 외부에서 오지만 런타임 정보가 아닌 경우:**

```tsx
export async function generateMetadata() {
  'use cache'
  const { title, description } = await db.query('site-metadata')
  return { title, description }
}
```

**해결 B — 진짜 런타임 데이터가 필요한 경우:** 페이지에 Dynamic marker Suspense 컴포넌트를 추가해 페이지를 dynamic으로 표시한다.

> 📎 출처: [generateMetadata + Cache Components](https://nextjs.org/docs/app/api-reference/functions/generate-metadata)

***

## 6. Sitemap 주의

### Google은 `priority`/`changefreq`를 무시한다

Sitemap의 `<priority>`와 `<changefreq>` 필드는 **Google이 수년간 무시**하고 있다. Next.js 문서 예시에는 여전히 포함되어 있지만, 실용적으로는 **`lastModified`만 의미 있다**. Bing 등 다른 엔진은 참조할 수 있으므로 필수 제거는 아니지만, 유지보수 비용을 만드는 건 피한다.

### Next.js 16 `generateSitemaps` breaking change

분할 sitemap의 `id` 파라미터가 **`Promise<string>`**이 되었다. 기존 Next.js 15 코드는 깨진다.

```tsx
// ❌ Next.js 15
export default async function sitemap({ id }: { id: number }) { /* ... */ }

// ✅ Next.js 16
export default async function sitemap(props: {
  id: Promise<string>
}): Promise<MetadataRoute.Sitemap> {
  const id = await props.id
  // ...
}
```

> 📎 출처: [generateSitemaps](https://nextjs.org/docs/app/api-reference/functions/generate-sitemaps)

***

## 7. 안티패턴

```tsx
// ❌ Next.js 16 deprecated
<Image src="/hero.jpg" priority />

// ❌ 잘못된 import 경로 (14.0.0 이전)
import { ImageResponse } from 'next/server'
// ✅
import { ImageResponse } from 'next/og'

// ❌ Edge runtime 강제 — 불필요
export const runtime = 'edge'

// ❌ HowTo rich result 기대
{ '@type': 'HowTo', step: [...] }

// ❌ region-only hreflang
alternates: { languages: { 'UK': '...' } }
// ✅ 언어 또는 언어-지역 (x-default는 권장)
alternates: { languages: { en: '...', 'en-GB': '...', 'x-default': '...' } }

// ❌ metadataBase 없이 상대 경로 — 엉뚱한 origin, 경고만 나옴
openGraph: { images: ['/og.png'] }

// ❌ 'use client' 파일에서 metadata export — 빌드 에러
'use client'
export const metadata = { title: '...' }
// ✅ page는 Server Component로 두고 상호작용만 Client Component로 분리한다

// ❌ staging을 robots.txt disallow로만 막기 — 색인을 막지 못한다 (§1.2)

// ❌ 페이지마다 동일한 title/description
```

***

> 📎 관련: [accessibility.md](accessibility.md) (라우트 공지와 title의 관계) · [i18n.md](i18n.md) · [monitoring.md](monitoring.md) (Core Web Vitals) · [`metadata.md`](vendor/vercel/nextjs/references/metadata.md) (Metadata API 기본 사용법·동적 OG·sitemap API)
