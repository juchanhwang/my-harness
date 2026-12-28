# Domain-Driven Design

> **읽는 때**: 처음부터 적용하는 기본값이 아니다. 모든 기능은 서비스 함수로 시작하고, [code-quality.md의 신호](code-quality.md#2-구조를-언제-올릴까)가 보인 기능에서만 필요한 패턴을 꺼내 쓴다. 신호가 없는 기능에 Aggregate·Repository 인터페이스·Domain Event를 만들면 매핑 코드만 늘고 고칠 곳이 많아진다.

## 목차

1. [핵심 개념](#핵심-개념)
2. [Tactical Patterns](#tactical-patterns)
3. [Application Service (Use Case)](#application-service-use-case)
4. [Anti-Corruption Layer (ACL)](#anti-corruption-layer-acl)
5. [Repository Pattern (DDD 관점)](#repository-pattern-ddd-관점)
6. [Hexagonal Architecture (Ports & Adapters)](#hexagonal-architecture-ports--adapters)
7. [실무 적용 가이드](#실무-적용-가이드)

## 핵심 개념

### Ubiquitous Language (보편 언어)

도메인 전문가와 개발자가 **같은 용어**를 사용한다. 코드, 문서, 대화 모두 동일한 언어.

```typescript
// ❌ 기술 중심 네이밍
class TransactionProcessor {
  async processRecord(data: Record<string, unknown>) { ... }
}

// ✅ 도메인 중심 네이밍
class PaymentService {
  async chargeCustomer(payment: Payment): Promise<PaymentResult> { ... }
}
```

### Bounded Context (경계 컨텍스트)

같은 단어가 다른 맥락에서 다른 의미를 가질 수 있다. 각 컨텍스트는 자체 모델을 가진다.

```
"Account"의 의미:
- 결제 컨텍스트: 결제 수단, 잔액
- 인증 컨텍스트: 로그인 정보, 권한
- 배송 컨텍스트: 배송 주소

각 컨텍스트에서 Account는 별도 모델로 존재
```

## Tactical Patterns

아래 예시는 이어지는 한 벌의 코드다. 도메인 예외는 [error-handling.md](error-handling.md#2-custom-error-classes-설계)의 클래스를 상속해 중앙 error handler가 그대로 응답으로 바꾸게 한다.

```typescript
class DomainError extends BusinessRuleError {} // 422
class ConcurrencyError extends ConflictError {} // 409
```

### Entity

고유 식별자로 구분. 시간에 따라 상태가 변함. 비즈니스 규칙을 메서드로 캡슐화.

```typescript
class Product {
  constructor(
    public readonly id: string,
    private name: string,
    private price: Money,
    private status: 'active' | 'discontinued',
  ) {}

  updatePrice(newPrice: Money): void {
    if (this.status === 'discontinued') {
      throw new DomainError('Cannot update discontinued product');
    }
    this.price = newPrice;
  }
}
// Aggregate Root도 Entity다. 전체 예시는 아래 Aggregate 절 참고.
```

### Value Object

식별자 없음. 속성으로 비교. 불변.

```typescript
class Money {
  constructor(
    public readonly amount: number, // 통화의 최소 단위 정수 (KRW는 원, USD는 센트)
    public readonly currency: string,
  ) {
    if (!Number.isSafeInteger(amount) || amount < 0) {
      throw new DomainError('Amount must be a non-negative integer');
    }
    if (!['KRW', 'USD', 'EUR'].includes(currency)) {
      throw new DomainError(`Unsupported currency: ${currency}`);
    }
  }

  add(other: Money): Money {
    this.assertSameCurrency(other);
    return new Money(this.amount + other.amount, this.currency);
  }

  subtract(other: Money): Money {
    this.assertSameCurrency(other);
    return new Money(this.amount - other.amount, this.currency);
  }

  multiply(factor: number): Money {
    return new Money(Math.round(this.amount * factor), this.currency);
  }

  equals(other: Money): boolean {
    return this.amount === other.amount && this.currency === other.currency;
  }

  private assertSameCurrency(other: Money): void {
    if (this.currency !== other.currency) throw new DomainError('Currencies must match');
  }
}
```

### Aggregate

관련 Entity와 Value Object의 클러스터. Aggregate Root를 통해서만 접근. `version` 필드로 낙관적 동시성 제어.

```typescript
// Order가 Aggregate Root
// OrderItem은 Order를 통해서만 접근/수정

class OrderItem {
  constructor(
    public readonly productId: string,
    public readonly quantity: number,
    public readonly price: Money,
  ) {
    if (!Number.isInteger(quantity) || quantity < 1) {
      throw new DomainError('Quantity must be a positive integer');
    }
  }
}

interface OrderState {
  id: string;
  userId: string;
  status: 'draft' | 'submitted' | 'paid' | 'cancelled';
  items: readonly OrderItem[];
  total: Money | null; // submit 때 확정한 결제 금액
  version: number;     // 0이면 아직 저장된 적 없음
}

class Order {
  private events: OrderEvent[] = [];

  private constructor(private readonly state: OrderState) {}

  static create(userId: string): Order {
    const id = crypto.randomUUID();
    const order = new Order({ id, userId, status: 'draft', items: [], total: null, version: 0 });
    order.events.push({ type: 'order.created', data: { orderId: id, userId } });
    return order;
  }

  // 저장된 상태를 복원한다 — Repository 전용, 이벤트를 만들지 않는다
  static restore(state: OrderState): Order {
    return new Order(state);
  }

  get id(): string { return this.state.id; }
  getState(): Readonly<OrderState> { return this.state; }

  // price는 클라이언트 값이 아니라 서버가 조회한 상품 가격이다
  addItem(productId: string, quantity: number, price: Money): void {
    this.assertDraft();
    const existing = this.state.items.find(i => i.productId === productId);
    const item = new OrderItem(productId, quantity + (existing?.quantity ?? 0), price);
    this.state.items = [...this.state.items.filter(i => i !== existing), item];
  }

  removeItem(productId: string): void {
    this.assertDraft();
    this.state.items = this.state.items.filter(i => i.productId !== productId);
  }

  getSubtotal(): Money {
    const [first, ...rest] = this.state.items.map(i => i.price.multiply(i.quantity));
    if (!first) throw new DomainError('Order has no items');
    return rest.reduce((sum, price) => sum.add(price), first);
  }

  submit(total: Money): void {
    this.assertDraft(); // 상태를 검사하지 않으면 다시 제출할 때마다 결제 이벤트가 또 나간다
    if (this.state.items.length === 0) {
      throw new DomainError('Cannot submit empty order');
    }
    this.state.status = 'submitted';
    this.state.total = total;
    this.events.push({
      type: 'order.submitted',
      data: { orderId: this.id, totalAmount: total.amount, currency: total.currency },
    });
  }

  peekEvents(): readonly OrderEvent[] { return this.events; }

  // 커밋된 뒤 Repository가 호출한다. 커밋 전에 비우면 롤백됐을 때 이벤트가 사라진다
  markSaved(): void {
    this.state.version += 1;
    this.events = [];
  }

  private assertDraft(): void {
    if (this.state.status !== 'draft') throw new DomainError('Order is not a draft');
  }
}
```

### Domain Events

도메인에서 발생한 중요한 사실. 다른 Bounded Context에 전파.

```typescript
// Aggregate별 이벤트를 discriminated union으로 정의 → 타입 안전
type OrderEvent =
  | { type: 'order.created'; data: { orderId: string; userId: string } }
  | { type: 'order.submitted'; data: { orderId: string; totalAmount: number; currency: string } }
  | { type: 'order.cancelled'; data: { orderId: string; reason: string } };
```

**발행은 Transactional Outbox로 한다.** Aggregate를 저장하는 트랜잭션에서 `outbox_events`에 함께 적고(아래 Repository의 `save`), relay가 구독자마다 있는 큐로 옮긴다. 커밋 뒤 메모리에서 dispatch하면 그 사이 프로세스가 죽었을 때 이벤트가 사라져 결제가 시작되지 않는다. 메모리 dispatch는 로컬 캐시 비우기처럼 잃어도 되는 일에만 쓴다.

```typescript
// 구독자 — 같은 이벤트가 두 번 올 수 있으므로 멱등해야 한다
const paymentWorker = new Worker('order-payment', async (job) => {
  const { orderId } = job.data;
  // 외부 결제 호출은 DB 트랜잭션 밖에서, 주문마다 고정된 멱등 키로 한다
  await paymentService.payForOrder(orderId, `order-${orderId}-payment`);
}, { connection });
paymentWorker.on('error', (err) => console.error('Worker error:', err.message));
```

> 테이블·relay·큐 연결의 정의는 [message-queues.md](message-queues.md#outbox-pattern-transactional-outbox), 결제 행 저장 → 외부 호출 → 결과 반영 순서의 전체 코드는 [distributed-systems.md](distributed-systems.md#idempotency-설계)에 있다.

### Domain Service

여러 Aggregate에 걸친 비즈니스 로직. 단일 Entity에 속하지 않는 도메인 규칙을 캡슐화. 인프라 의존성 없이 순수 도메인 객체만 사용.

```typescript
type UserTier = 'basic' | 'premium' | 'vip';

// 주문 금액 계산 시 사용자 등급별 할인 적용 — Order와 User 두 Aggregate 관련
class OrderPricingService {
  calculateTotal(order: Order, userTier: UserTier): Money {
    const subtotal = order.getSubtotal();
    const discountRate = userTier === 'vip' ? 0.1 : userTier === 'premium' ? 0.05 : 0;
    return subtotal.multiply(1 - discountRate);
  }
}
```

> Entity/VO 메서드 vs Domain Service: 로직이 단일 Aggregate 내부에서 완결되면 Entity 메서드. 여러 Aggregate가 관여하면 Domain Service로 분리.

## Application Service (Use Case)

도메인 객체를 조합하여 비즈니스 흐름을 실행. 트랜잭션 경계·소유권 확인·외부 호출 순서를 조율. **도메인 로직은 포함하지 않는다.**

```typescript
class SubmitOrderUseCase {
  constructor(
    private readonly orderRepo: OrderRepository,
    private readonly userService: UserService, // 다른 기능은 저장소가 아니라 서비스로 부른다
    private readonly pricingService: OrderPricingService,
  ) {}

  // userId는 body가 아니라 인증 토큰에서 온 값이다
  async execute(orderId: string, userId: string): Promise<void> {
    // 조회 조건에 userId를 넣는다. 남의 주문은 없는 주문과 똑같이 404가 된다
    const order = await this.orderRepo.findOwned(orderId, userId);
    if (!order) throw new NotFoundError('Order', orderId);

    const user = await this.userService.getById(userId); // 없으면 NotFoundError

    const total = this.pricingService.calculateTotal(order, user.tier);

    order.submit(total);               // 도메인 규칙은 Aggregate 내부
    await this.orderRepo.save(order);  // 영속화 + outbox 기록 (한 트랜잭션)
  }
}
```

> Application Service vs Domain Service: Application Service는 흐름 조율(orchestration)만 한다. `if/else` 비즈니스 규칙이 보이면 Domain Service나 Entity로 옮겨라.

## Anti-Corruption Layer (ACL)

외부 시스템의 모델이 내부 도메인 모델을 오염시키지 않도록 번역 계층을 둔다.

```typescript
import Stripe from 'stripe';

type PaymentStatus = 'completed' | 'processing' | 'failed';

// Port — 도메인 쪽 언어로 정의한다
interface PaymentGateway {
  charge(
    payment: { orderId: string; amount: Money; customerId: string; paymentMethodId: string },
    idempotencyKey: string,
  ): Promise<{ id: string; status: PaymentStatus }>;
}

// 외부 결제 API의 응답을 내부 도메인 모델로 변환 (저장된 결제 수단으로 서버에서 결제)
class PaymentGatewayAdapter implements PaymentGateway {
  constructor(private readonly client: Stripe) {}

  async charge(
    payment: Parameters<PaymentGateway['charge']>[0],
    idempotencyKey: string,
  ): Promise<{ id: string; status: PaymentStatus }> {
    try {
      // Charges API는 신규 연동에 쓸 수 없다 — PaymentIntents를 쓴다
      const intent = await this.client.paymentIntents.create({
        amount: payment.amount.amount,
        currency: payment.amount.currency.toLowerCase(),
        customer: payment.customerId,
        payment_method: payment.paymentMethodId,
        confirm: true,
        off_session: true, // 사용자가 화면에 없는 결제
        metadata: { orderId: payment.orderId },
      }, { idempotencyKey });
      return { id: intent.id, status: this.mapStatus(intent.status) };
    } catch (err) {
      // 카드 거절은 확정된 실패다. 타임아웃·5xx는 결과를 모르므로 그대로 던져 같은 키로 재시도하게 한다
      if (err instanceof Stripe.errors.StripeCardError && err.payment_intent) {
        return { id: err.payment_intent.id, status: this.mapStatus(err.payment_intent.status) };
      }
      throw err;
    }
  }

  private mapStatus(stripeStatus: Stripe.PaymentIntent.Status): PaymentStatus {
    switch (stripeStatus) {
      case 'succeeded':
        return 'completed';
      case 'requires_payment_method': // 거절됨
      case 'requires_action':         // 추가 인증이 필요하지만 사용자가 화면에 없다
      case 'canceled':
        return 'failed';
      default: // 모르는 상태를 실패로 처리하면 청구된 주문이 취소된다
        return 'processing';
    }
  }
}
```

## Repository Pattern (DDD 관점)

Aggregate의 영속성을 추상화. 컬렉션처럼 사용. Optimistic concurrency로 동시 수정 충돌을 감지.

> **트랜잭션 API 동작 원리·격리 수준·lock 사용법**은 [database.md](database.md#6-transaction-isolation-levels)에, `DrizzleDB` 타입과 테이블·relation 정의 방법은 [drizzle-orm.md](drizzle-orm.md)에 있다. `orders`에는 `version INTEGER NOT NULL`을, `order_items`에는 PK `(order_id, product_id)`를 둔다.

```typescript
interface OrderRepository {
  /** 소유권을 확인하지 않는다 — Worker 등 내부 처리 전용 */
  findById(id: string): Promise<Order | null>;
  /** 사용자 요청은 이 메서드로 조회한다 */
  findOwned(id: string, userId: string): Promise<Order | null>;
  save(order: Order): Promise<void>;
}

class DrizzleOrderRepository implements OrderRepository {
  constructor(private readonly db: DrizzleDB) {}

  findById(id: string): Promise<Order | null> {
    return this.findOne(eq(orders.id, id));
  }

  findOwned(id: string, userId: string): Promise<Order | null> {
    return this.findOne(and(eq(orders.id, id), eq(orders.userId, userId)));
  }

  async save(order: Order): Promise<void> {
    const { id, userId, status, items, total, version } = order.getState();

    await this.db.transaction(async (tx) => {
      const values = {
        status,
        totalAmount: total?.amount ?? null,
        currency: total?.currency ?? null,
        version: version + 1,
      };

      if (version > 0) {
        // Optimistic concurrency: 읽은 version 그대로일 때만 저장한다
        const updated = await tx.update(orders)
          .set(values)
          .where(and(eq(orders.id, id), eq(orders.version, version)))
          .returning({ id: orders.id });
        // node-postgres 결과에는 rowsAffected가 없다. returning()으로 받은 행 수로 판정한다
        if (updated.length === 0) {
          throw new ConcurrencyError(`Order '${id}' was modified by another request.`);
        }
      } else {
        await tx.insert(orders).values({ ...values, id, userId });
      }

      // Sync items
      await tx.delete(orderItems).where(eq(orderItems.orderId, id));
      if (items.length > 0) {
        await tx.insert(orderItems).values(items.map(item => ({
          orderId: id,
          productId: item.productId,
          quantity: item.quantity,
          price: item.price.amount,
          currency: item.price.currency,
        })));
      }

      // 도메인 이벤트를 같은 트랜잭션에서 outbox에 기록한다. 발행은 relay가 맡는다
      const events = order.peekEvents();
      if (events.length > 0) {
        await tx.insert(outboxEvents).values(events.map(event => ({
          aggregateType: 'Order',
          aggregateId: id,
          eventType: event.type,
          payload: event.data, // JSONB — 객체를 그대로 넣는다
        })));
      }
    });

    order.markSaved(); // 커밋된 뒤에만 version을 올리고 이벤트를 비운다
  }

  private async findOne(where: SQL | undefined): Promise<Order | null> {
    const row = await this.db.query.orders.findFirst({
      where: and(where, isNull(orders.deletedAt)),
      with: { items: true },
    });
    if (!row) return null;

    // DB row → Domain model (version 포함)
    return Order.restore({
      id: row.id,
      userId: row.userId,
      status: row.status,
      items: row.items.map(
        i => new OrderItem(i.productId, i.quantity, new Money(i.price, i.currency)),
      ),
      total: row.totalAmount !== null && row.currency !== null
        ? new Money(row.totalAmount, row.currency)
        : null,
      version: row.version,
    });
  }
}
```

`ConcurrencyError`가 나면 Aggregate를 **다시 조회해** 처음부터 실행한다. 같은 객체로 `save()`만 다시 부르면 또 실패한다. 사용자 요청은 409로 응답하고, Worker는 job 재시도에 맡긴다.

## Hexagonal Architecture (Ports & Adapters)

비즈니스 로직을 인프라에서 분리. 외부 의존성은 Port(인터페이스)로 정의, Adapter로 구현.

**쓰는 조건**: 같은 규칙을 부르는 입구가 여럿이거나(HTTP + 큐 + CLI), 바깥쪽 구현을 실제로 바꿔 끼운다(외부 결제사 교체, 테스트용 fake). 둘 다 아니면 기능 폴더 안의 서비스와 저장소로 충분하다.

```
        ┌──────────────────────────────────────┐
        │            Application               │
        │  ┌────────────────────────────────┐  │
  HTTP ─┤  │        Domain Core             │  ├── PostgreSQL
  gRPC ─┤  │  (Entities, Value Objects,     │  ├── Redis
  CLI  ─┤  │   Services, Domain Events)     │  ├── Stripe API
        │  └────────────────────────────────┘  │
        │    Ports (interfaces)                │
        └──────────────────────────────────────┘
         Adapters        Adapters
         (Driving)       (Driven)
```

계층 폴더는 **그 기능 폴더 안에만** 만든다. `src/` 바로 아래에 `domain/`·`application/`·`infrastructure/`를 두면 기능 하나를 고칠 때 세 폴더를 오가야 한다.

```
src/modules/
├── orders/                  # 규칙이 많고 입구가 여럿인 기능
│   ├── domain/              # 순수 비즈니스 로직 (의존성 없음)
│   │   ├── entities/
│   │   ├── value-objects/
│   │   ├── events/
│   │   └── services/        # Domain Services
│   ├── application/         # Use cases, Ports 정의
│   │   ├── ports/           # 인터페이스 (Repository, Gateway 등)
│   │   ├── use-cases/       # Application Services
│   │   └── dto/
│   └── infrastructure/      # Adapters 구현
│       ├── persistence/     # DB 구현체 (Drizzle)
│       ├── messaging/       # Outbox relay, 메시지 큐 (BullMQ)
│       ├── external/        # 외부 API (Stripe, SendGrid)
│       └── http/            # HTTP 라우트 (Fastify 또는 NestJS)
└── users/                   # 나머지 기능은 평평하게 둔다
```

## 실무 적용 가이드

### 어떤 신호에 어떤 패턴을 쓰나

프로젝트 종류나 규모로 미리 정하지 않는다. 고치려는 기능의 코드에 보이는 신호로 정하고, 그 기능에만 적용한다.

| 코드에 보이는 신호 | 쓸 패턴 |
| --- | --- |
| 확인 후 저장·조회만 한다 | 없음. 서비스 함수 그대로 |
| 계산하거나 조건으로 판단한다 | 순수 함수 (`<기능>.rules.ts`). 이 문서의 패턴은 아직 필요 없다 |
| 같은 규칙이 두 곳에 있거나, 서비스마다 상태를 꺼내 판단하고 다시 써 넣는다 | 상태를 받아 다음 상태를 돌려주는 함수로 모은다. 상태 변경의 종류가 많으면 [Entity](#entity)의 메서드로 둔다 |
| 금액·기간처럼 단위와 검증이 따라다니는 값을 여러 함수가 따로 검사한다 | [Value Object](#value-object) |
| 여러 데이터가 **항상 함께** 맞아야 하는데, 일부만 고치는 코드가 있다 | [Aggregate](#aggregate) + version 필드 |
| 한 변경이 다른 Aggregate의 규칙을 실행시켜야 한다 | [Domain Event](#domain-events) + outbox |
| 외부·레거시의 용어와 데이터 모양이 우리 코드로 번진다 | [ACL](#anti-corruption-layer-acl) |

### 실무 원칙

Aggregate를 쓰기로 한 기능에서 지킨다. 서비스 함수로 충분한 기능에는 적용하지 않는다.

1. **도메인 모델에 인프라 의존성 없음**: Entity/VO는 순수 TypeScript
2. **Aggregate는 작게**: 한 트랜잭션 = 한 Aggregate만 수정
3. **Aggregate 간 참조는 ID로**: 직접 객체 참조 금지
4. **도메인 이벤트로 Aggregate 간 통신**: 느슨한 결합. 이벤트는 Aggregate와 같은 트랜잭션에서 outbox에 기록
5. **Repository는 Aggregate Root당 하나**: 하위 Entity는 Root를 통해 접근
6. **Ubiquitous Language 유지**: 코드 리뷰에서 네이밍 검증
7. **Optimistic Concurrency**: Aggregate에 version 필드 필수, Repository save 시 version check

---

## Related

- [architecture.md](architecture.md) — 레이어 분리·Plugin 경계
- [message-queues.md](message-queues.md) — Outbox 테이블·relay·구독자 큐
- [distributed-systems.md](distributed-systems.md) — 멱등 키·분산 락
- [data-patterns.md](data-patterns.md) — Event Sourcing·CQRS
- [database.md](database.md) — Transaction API·Repository 구현
- [testing.md](testing.md) — Aggregate 단위 테스트
