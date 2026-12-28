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

### Service 테스트 (비즈니스 로직)

```typescript
// services/order.service.test.ts
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { OrderService } from './order.service.js';
import { NotFoundError } from '../errors/http.js';
import type { OrderRepository } from '../repositories/order.repository.js';
import type { ProductRepository } from '../repositories/product.repository.js';

describe('OrderService', () => {
  const createWithItems = vi.fn<OrderRepository['createWithItems']>();
  const findByIds = vi.fn<ProductRepository['findByIds']>();
  // 이 테스트가 쓰는 메서드만 채운다. 나머지를 부르면 바로 실패한다
  const orderService = new OrderService(
    { createWithItems } as unknown as OrderRepository,
    { findByIds } as unknown as ProductRepository,
  );

  beforeEach(() => {
    vi.resetAllMocks();
    findByIds.mockResolvedValue([{ id: 1, name: 'Item A', price: 10000, stock: 5 }]);
  });

  describe('create', () => {
    it('should price the order from the product, not from the client', async () => {
      await orderService.create(1, [{ productId: 1, quantity: 2 }]);

      expect(createWithItems).toHaveBeenCalledWith(
        1,
        [{ productId: 1, quantity: 2, unitPrice: 10000 }],
        20000,
      );
    });

    it('should throw when the product does not exist', async () => {
      await expect(
        orderService.create(1, [{ productId: 999, quantity: 1 }]),
      ).rejects.toThrow(NotFoundError);
      expect(createWithItems).not.toHaveBeenCalled();
    });
  });
});
```

재고 부족은 DB의 조건부 `UPDATE`가 판정하므로 mock으로는 확인할 수 없다. 동시 주문이 재고를 넘기지 않는지와 함께 실제 DB를 쓰는 통합 테스트로 확인한다.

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

Integration test는 **여러 계층(HTTP → Service → Repository → DB)을 함께 실행**하여 실제 동작을 검증한다. Unit test가 mock 기반으로 빠르게 실행되는 반면, integration test는 실제 DB, 실제 HTTP framework stack을 사용한다.

### 원칙

* **실제 DB 사용** — In-memory DB가 아닌 프로덕션과 같은 종류의 DB (PostgreSQL)
* **외부 서비스만 Mock** — 결제, 이메일, SMS 등 외부 API는 Mock/Fake로 대체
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

* **Unit test**: Mock/Stub으로 의존성 격리
* **Integration test**: 실제 DB, 실제 HTTP framework 스택. 외부 API만 Mock
* **외부 서비스는 항상 Mock** — 결제 API, 이메일, SMS 등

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

1. **Service 로직은 unit test** — Mock으로 빠르게, 비즈니스 규칙 검증
2. **API endpoint는 integration test** — 실제 HTTP framework + 실제 DB
3. **외부 서비스는 항상 격리** — Mock/Fake로 대체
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
