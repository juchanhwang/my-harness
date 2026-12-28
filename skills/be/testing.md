# Testing

## 목차

1. [테스트 피라미드](#1-테스트-피라미드)
2. [Unit Testing (Vitest)](#2-unit-testing-vitest)
3. [Integration Testing 전략](#3-integration-testing-전략)
4. [Test Doubles 전략](#4-test-doubles-전략)
5. [CI/CD Integration](#5-cicd-integration)
6. [핵심 원칙 요약](#6-핵심-원칙-요약)

## 1. 테스트 피라미드

```
         /  E2E  \        — 적게, 핵심 플로우만
        / Integration \    — 중간, API + DB 통합
       /   Unit Tests   \  — 많이, 순수 로직 위주
```

### 목표 커버리지

* **Unit**: 80%+ (비즈니스 로직, 유틸리티)
* **Integration**: 핵심 API endpoint 전수
* **E2E**: 주요 사용자 시나리오 (결제, 가입 등)

## 2. Unit Testing (Vitest)

### 설정

```typescript
// vitest.config.ts
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    globals: true,
    environment: 'node',
    include: ['src/**/*.test.ts'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      include: ['src/**/*.ts'], // 테스트가 한 번도 부르지 않은 파일도 0%로 센다
      thresholds: {
        statements: 80,
        branches: 75,
        functions: 80,
        lines: 80,
      },
    },
  },
});
```

### 업무 규칙 테스트 (대역 없음)

계산과 판단을 순수 함수로 빼 두면([architecture.md](architecture.md#업무-규칙-예제)) mock 없이 경계값을 확인할 수 있다. 단위 테스트의 대부분이 이 모양이어야 한다.

```typescript
// modules/orders/order.rules.test.ts
import { describe, expect, it } from 'vitest';
import { NotFoundError } from '../../errors/http.js';
import { priceOrder } from './order.rules.js';

describe('priceOrder', () => {
  const prices = new Map([[1, 10_000], [2, 3_000]]);

  it('should price the order from the product, not from the client', () => {
    const { lines, totalAmount } = priceOrder(
      [{ productId: 1, quantity: 2 }, { productId: 2, quantity: 1 }],
      prices,
    );

    expect(lines[0]).toEqual({ productId: 1, quantity: 2, unitPrice: 10_000 });
    expect(totalAmount).toBe(23_000);
  });

  it('should throw when the product does not exist', () => {
    expect(() => priceOrder([{ productId: 999, quantity: 1 }], prices)).toThrow(NotFoundError);
  });
});
```

경계는 양쪽을 모두 확인한다. 기한이 있으면 「기한 직전·정각·직후」, 한도가 있으면 「한도까지·하나 초과」다. 시각은 인자로 넘기므로 시계를 가짜로 바꿀 필요가 없다.

### Service 테스트

규칙을 빼면 Service에는 읽기 → 판단 → 저장의 순서와 트랜잭션만 남는다. 이것은 **실제 DB를 쓰는 통합 테스트**로 확인한다. Repository를 mock으로 바꿔 어떤 인자로 불렸는지 검사하면, 동작이 같아도 내부 구조를 옮길 때마다 테스트가 깨진다. 재고 부족처럼 조건부 `UPDATE`가 판정하는 것과 동시 주문은 mock으로는 아예 확인할 수 없다.

Service가 외부 서비스(결제, 메일)를 부르면 그 부분만 fake로 바꾼다 ([Test Doubles 전략](#4-test-doubles-전략)).

### 유틸리티 테스트

```typescript
// utils/retry.test.ts
describe('withRetry', () => {
  it('should succeed on first attempt', async () => {
    const fn = vi.fn().mockResolvedValue('ok');
    const result = await withRetry(fn, { maxRetries: 3, baseDelayMs: 10, maxDelayMs: 100 });

    expect(result).toBe('ok');
    expect(fn).toHaveBeenCalledOnce();
  });

  it('should retry on failure and succeed', async () => {
    const fn = vi.fn()
      .mockRejectedValueOnce(new Error('fail'))
      .mockRejectedValueOnce(new Error('fail'))
      .mockResolvedValue('ok');

    const result = await withRetry(fn, { maxRetries: 3, baseDelayMs: 10, maxDelayMs: 100 });

    expect(result).toBe('ok');
    expect(fn).toHaveBeenCalledTimes(3);
  });

  it('should throw after max retries', async () => {
    const fn = vi.fn().mockRejectedValue(new Error('persistent fail'));

    await expect(
      withRetry(fn, { maxRetries: 2, baseDelayMs: 10, maxDelayMs: 100 }),
    ).rejects.toThrow('persistent fail');
    expect(fn).toHaveBeenCalledTimes(3); // initial + 2 retries
  });
});
```

## 3. Integration Testing 전략

Integration test는 **여러 계층(HTTP → Service → Repository → DB)을 함께 실행**하여 실제 동작을 검증한다. Unit test가 DB 없이 빠르게 실행되는 반면, integration test는 실제 DB, 실제 HTTP framework stack을 사용한다.

### 원칙

* **실제 DB 사용** — In-memory DB가 아닌 프로덕션과 같은 종류의 DB (PostgreSQL)
* **외부 서비스만 대역** — 결제, 이메일, SMS 등 외부 API는 Fake(어려우면 Mock)로 대체
* **테스트 격리** — 각 테스트는 독립적으로 실행 (beforeEach에서 DB clean)
* **테스트 DB 확인** — DB를 비우기 전에 `TEST_DATABASE_URL`이 있고 DB 이름이 `_test`로 끝나는지 검사하고, 아니면 중단한다. `DATABASE_URL`로 대신하면 개발 DB가 비워진다
* **End-to-end 커버** — request parsing부터 response serialization까지 전체 flow

### 검증 포인트

* HTTP status code, response body 구조
* DB 상태 변화 (insert, update, delete 효과)
* Side effect (이벤트 발행, 큐 메시지 등)
* 인증/인가 flow (토큰 검증, 권한 체크)
* Error handling (4xx, 5xx 응답 형식)

> **Fastify `app.inject()` 기반 통합 테스트 구현**(buildApp 패턴, Setup/Teardown, 인증 토큰 발급, DB clean)은 [fastify/testing.md](fastify/testing.md)에 정식 정의가 있다.
> 이 파일은 framework 중립 통합 테스트 전략에 집중한다.

## 4. Test Doubles 전략

| 종류       | 용도            | 예제                                       |
| -------- | ------------- | ---------------------------------------- |
| **Stub** | 고정된 값 반환      | `vi.fn().mockResolvedValue(data)`        |
| **Mock** | 호출 여부/인자 검증   | `expect(mock).toHaveBeenCalledWith(...)` |
| **Spy**  | 실제 구현 유지 + 추적 | `vi.spyOn(service, 'method')`            |
| **Fake** | 간소화된 실제 구현    | In-memory DB, fake email sender          |

### 원칙

위에서부터 고르고, 안 될 때만 아래로 내려간다.

1. **대역 없이** — 업무 규칙은 값을 넣고 결과를 본다
2. **실제 구현** — DB는 테스트용 PostgreSQL을 쓴다
3. **Fake** — 결제·이메일·SMS 같은 외부 서비스. 보낸 내용이 남아 있어 결과로 확인할 수 있다
4. **Mock/Stub** — 시간 초과나 특정 오류처럼 fake로 만들기 어려운 상황, 호출 횟수 자체가 요구사항일 때(재시도)

* **한 테스트에 mock이 셋 이상이면** 테스트가 아니라 코드의 구조를 본다. 규칙이 I/O와 섞여 있다는 신호다
* **외부 서비스는 항상 격리** — 테스트에서 실제 결제 API나 메일 서버를 부르지 않는다

```typescript
// Fake 이메일 서비스 (integration test용)
class FakeEmailService implements EmailService {
  sent: Array<{ to: string; subject: string }> = [];

  async send(to: string, subject: string, body: string) {
    this.sent.push({ to, subject });
  }
}
```

## 5. CI/CD Integration

```yaml
# .github/workflows/test.yml
name: Test
on: [push, pull_request]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:<프로덕션과 같은 메이저>
        env:
          POSTGRES_DB: app_test # 이름이 _test로 끝나야 테스트가 시작된다
          POSTGRES_USER: test
          POSTGRES_PASSWORD: test
        ports: ['5432:5432']
        options: --health-cmd pg_isready --health-interval 10s --health-timeout 5s --health-retries 5

    steps:
      # action은 최신 릴리스의 커밋 SHA로 고정한다 (security.md의 공급망 항목)
      - uses: actions/checkout@<커밋 SHA>
      - uses: actions/setup-node@<커밋 SHA>
        with: { node-version: '<배포 이미지와 같은 버전>' }
      - run: npm ci
      - run: npm run test # migration은 테스트의 globalSetup이 적용한다
        env:
          TEST_DATABASE_URL: postgresql://test:test@localhost:5432/app_test
```

## 6. 핵심 원칙 요약

1. **업무 규칙은 unit test** — 순수 함수로 빼서 대역 없이 경계값 검증
2. **Service와 API endpoint는 integration test** — 실제 HTTP framework + 실제 DB
3. **외부 서비스는 항상 격리** — Fake로 대체하고, 안 되면 Mock
4. **CI에서 반드시 실행** — PR merge 전 모든 테스트 통과 필수
5. **테스트 DB는 격리** — 이름이 `_test`로 끝나는 전용 DB만 쓰고, 테스트마다 클린업
6. **커버리지는 목표가 아닌 최소 기준** — 80%는 넘기되 100% 강박 금지

---

## Related

- [fastify/testing.md](fastify/testing.md) — Fastify `app.inject()` 기반 통합 테스트 구현
- [api-design.md](api-design.md) — REST 엔드포인트 설계·테스트 대상
- [domain-driven-design.md](domain-driven-design.md) — Aggregate 단위 테스트
- [drizzle-orm.md](drizzle-orm.md) — DB 테스트 세팅·transaction rollback
- [observability.md](observability.md) — 테스트 환경 로깅·trace
