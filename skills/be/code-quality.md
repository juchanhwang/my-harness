# Code Quality

**좋은 백엔드 코드는 이해하기 쉽고 변경하기 쉬운 코드다. 구조는 업무 규칙의 복잡도만큼만 둔다.**

판단 기준은 가독성·예측 가능성·응집도·결합도 네 가지다. 규칙마다 코드를 보고 예/아니오로 답할 수 있는 질문으로 적었다. 이 네 가지 묶음은 업계 표준이 아니라 Toss Frontend Fundamentals의 「좋은 코드를 위한 4가지 기준」을 서버 코드에 맞춘 것이다. 응집도와 결합도는 1970년대부터 쓰인 일반 개념이다. 폴더와 계층의 모양은 [architecture.md](architecture.md)에 있다.

## 목차

1. [무엇을 나눌까](#1-무엇을-나눌까) — 요청 해석·업무 규칙·데이터 접근
2. [구조를 언제 올릴까](#2-구조를-언제-올릴까) — 신호표와 올리는 순서
3. [가독성](#3-가독성)
4. [예측 가능성](#4-예측-가능성) — 이름에 없는 일, 숨은 전제, 의존성
5. [응집도](#5-응집도) — 상태 해석, 규칙 함수의 인자, 조회 준비, 원본 기록, 새 기능을 둘 서비스 파일
6. [결합도](#6-결합도)
7. [과한 구조](#7-과한-구조)
8. [원칙 간 충돌 해결](#8-원칙-간-충돌-해결)
9. [리뷰·리팩토링 점검표](#9-리뷰리팩토링-점검표)

## 1. 무엇을 나눌까

**한 함수에 요청 해석, 업무 규칙, 데이터 접근 중 둘 이상이 있는가?** 확인 후 저장하는 정도를 넘으면 나눈다. 줄 수가 아니라 이 질문이 기준이다.

가장 자주 섞이는 것은 업무 규칙과 쿼리다.

```typescript
// ❌ 판단의 절반은 WHERE에, 절반은 코드에 있다.
// 「만료 시각과 같은 순간」을 테스트하려면 DB에 쿠폰을 만들어야 한다
async use(couponId: number, amount: number) {
  const [coupon] = await this.db.select().from(coupons)
    .where(and(eq(coupons.id, couponId), isNull(coupons.usedAt), gt(coupons.expiresAt, new Date())));
  if (!coupon || amount < coupon.minAmount) throw new BusinessRuleError('Coupon is not usable.');
  const discount = Math.min(Math.floor((amount * coupon.ratePercent) / 100), coupon.maxDiscount);
  await this.db.update(coupons).set({ usedAt: new Date() }).where(eq(coupons.id, couponId));
  return discount;
}
```

```typescript
// ✅ modules/coupons/coupon.rules.ts — 규칙 전부. DB 없이 경계값을 테스트한다
import type { coupons } from '../../db/schema/index.js'; // 타입만 가져온다

export type Coupon = typeof coupons.$inferSelect;

/** 쿠폰을 쓸 수 있는지 확인하고 할인 금액을 구한다 */
export function discountOf(coupon: Coupon, amount: number, now: Date): number {
  if (coupon.usedAt) throw new BusinessRuleError('Coupon is already used.');
  if (coupon.expiresAt <= now) throw new BusinessRuleError('Coupon has expired.');
  if (amount < coupon.minAmount) {
    throw new BusinessRuleError(`Order amount must be at least ${coupon.minAmount}.`);
  }
  return Math.min(Math.floor((amount * coupon.ratePercent) / 100), coupon.maxDiscount);
}

// modules/coupons/coupon.service.ts — 순서만 남는다: 읽고, 판단하고, 저장한다
async use(couponId: number, amount: number, tx: Tx) {
  const coupon = await this.couponRepo.findByIdForUpdate(couponId, tx);
  if (!coupon) throw new NotFoundError('Coupon', couponId);
  const now = new Date();
  const discount = discountOf(coupon, amount, now);
  await this.couponRepo.markUsed(coupon.id, now, tx);
  return discount;
}
```

- **저장소는 판단하지 않는다.** `findUsableCoupon`, `hasOverduePayment`처럼 규칙이 이름에 들어간 쿼리는 규칙을 둘로 나눈다. 저장소는 판단에 필요한 사실(만료 시각, 사용 시각)을 돌려주고, 규칙 함수가 판단한다
- **규칙이 SQL에 남아도 되는 경우**: 동시 요청을 `UPDATE … WHERE stock >= n` 하나로 판정할 때, 많은 행을 걸러야 해서 옮기면 느릴 때. 이유를 주석으로 남긴다

## 2. 구조를 언제 올릴까

모든 기능은 가장 단순한 모양으로 시작한다. **기능의 중요도나 예상 규모로 미리 정하지 않고, 지금 코드에 보이는 신호로 정한다.** 신호가 보인 기능만 한 단계 올린다.

| 코드에 보이는 신호 | 할 일 |
|---|---|
| 확인 후 저장·조회만 한다 | 서비스 함수 그대로 둔다. `rules.ts`도 만들지 않는다 |
| 계산하거나 조건으로 판단한다 (금액, 자격, 기한, 상태 변경 가능 여부) | 그 계산과 판단을 `<기능>.rules.ts`의 순수 함수로 뺀다 |
| 같은 규칙이 두 곳에 있거나, 서비스 함수마다 상태를 꺼내 판단하고 다시 써 넣는다 | 상태를 받아 다음 상태를 돌려주는 규칙 함수 하나로 모으고, 조회와 저장도 [한 함수로 묶는다](#53-잠금조회없음-확인은-한-함수로-묶는다) |
| 고칠 서비스 파일에 서로 다른 이유로 바뀌는 업무가 이미 여럿 모여 있다 | 이번에 더하거나 크게 고치는 업무만 [새 서비스 파일](#56-이미-여러-업무가-모인-서비스에-기능을-더할-때)로 나눈다 |
| 여러 데이터가 항상 함께 맞아야 하는데 일부만 고치는 코드가 있다 | [Aggregate](domain-driven-design.md#aggregate)로 묶는다 |

올리는 순서:

1. 코드를 쓰기 **전에** [파일 배치표](SKILL.md#코드를-쓰기-전-파일-배치표)를 메시지로 쓰고, 위 표의 신호와 하나씩 맞춰 본다
2. 신호가 있으면 동작을 그대로 둔 채 구조를 먼저 옮기고, 테스트를 통과시킨 뒤 따로 커밋한다
3. 그다음 기능을 더한다

버그를 고치는 중에는 구조를 옮기지 않는다. 무엇이 버그를 고쳤는지 알 수 없게 된다.

## 3. 가독성

- **예외 상황을 먼저 끝냈는가?** 중첩된 `if` 대신 앞에서 `throw`·`return`한다
- **서비스 함수를 위에서 아래로 읽으면 일의 순서가 보이는가?** 계산식이 순서를 가리면 이름 붙인 함수로 뺀다
- **뺀 함수를 이해하려고 원래 함수를 다시 읽어야 하는가?** 그렇다면 잘못 나눈 것이다. 다시 합친다
- **함수가 40줄쯤 되면** 나눌 곳이 있는지 살펴본다. 상한은 아니다(Google TypeScript 스타일 가이드의 점검 기준). 파일은 줄 수가 아니라 [바뀌는 이유](#56-이미-여러-업무가-모인-서비스에-기능을-더할-때)로 나눈다
- **이름이 업무 용어인가?** `processData`, `OrderManager`, `utils` 대신 기획과 API가 쓰는 말을 쓴다
- **주석이 코드에 없는 「왜」를 말하는가?** 잠그는 순서, 일부러 고른 느린 방법, 외부 시스템의 제약은 적는다. 코드를 그대로 옮긴 주석은 지운다

## 4. 예측 가능성

### 4.1 이름에 없는 일을 하지 않는다

**`get`·`find`·`is`·`lock`으로 시작하는 함수가 데이터를 바꾸는가?** 부르는 쪽은 이름만 보고 안전하다고 믿는다. 나중에 저장 지점에 알림이나 이벤트를 붙이면 엉뚱한 때에 나간다.

```typescript
// ❌ 조회처럼 보이지만 품절 상품을 지운다
async getCart(userId: number) { /* select … 그리고 delete */ }

// ✅ 조회는 계산만 한다. 지우는 일은 이름에 드러낸다
async getCart(userId: number) { return visibleItems(await this.cartRepo.findItems(userId)); }
async removeSoldOutItems(userId: number, tx: Tx) { /* delete */ }
```

### 4.2 전제를 타입이나 함수 하나로 지킨다

**「반드시 먼저 ○○한 값을 넘길 것」이라는 주석이 있는가?** 처리 전과 처리 후가 같은 타입이면 잘못 넘겨도 컴파일된다. 처리한 값만 밖으로 내보내거나, 두 타입을 나눈다.

```typescript
// ❌ 할인 전 줄인지 할인 후 줄인지 부르는 쪽이 기억해야 한다
function totalOf(lines: OrderLine[]): number

// ✅ 할인을 거친 값만 받는다
interface DiscountedLine extends OrderLine { discount: number }
function totalOf(lines: DiscountedLine[]): number
```

배열의 순서나 「같은 객체인지」에 기대어 저장할 것을 찾는 함수도 숨은 전제다. 바뀐 것을 값으로 돌려받는다.

### 4.3 한 줄 기준

- **무엇에 의존하는지 생성자에 모두 보이는가?** 메서드 안에서 저장소나 클라이언트를 `new`로 만들지 않는다. 같은 프로젝트의 서비스들은 의존성을 같은 방식으로 받는다
- **현재 시각과 난수를 규칙 함수가 스스로 만드는가?** 인자로 받는다. 한 요청 안에서는 `now`를 한 번만 만든다
- **호출하는 곳에 `true`·`false`가 그대로 적혀 있는가?** (`cancel(id, true)`) 함수를 둘로 나누거나 이름 있는 옵션으로 바꾼다
- **같은 종류의 실패를 어디서는 던지고 어디서는 `null`로 돌려주는가?** 없을 수 있는 조회는 `undefined`, 규칙 위반은 `AppError`로 통일한다 ([error-handling.md](error-handling.md))

## 5. 응집도

### 5.1 상태를 해석하는 곳은 하나다

**같은 컬럼 조합으로 상태를 판단하는 `if`가 두 곳 이상인가?** 상태가 하나 늘 때 빠뜨리는 곳이 생긴다. 상태를 정하는 함수 하나를 두고 모두 그 결과를 쓴다.

```typescript
// ❌ 상품 조회, 장바구니, 주문이 저마다 해석한다
if (product.stock > 0 && !product.hiddenAt) { /* … */ }

// ✅ modules/products/product.rules.ts
export type SaleStatus = 'on_sale' | 'sold_out' | 'hidden';

export function saleStatusOf(product: Pick<Product, 'stock' | 'hiddenAt'>): SaleStatus {
  if (product.hiddenAt) return 'hidden';
  return product.stock > 0 ? 'on_sale' : 'sold_out';
}
```

등급별 한도·요율처럼 종류에 따라 달라지는 값도 `Record<종류, 정책>` 표 하나에 모은다.

### 5.2 규칙 함수는 업무 객체를 받는다

**규칙에 조건을 하나 더할 때 부르는 곳까지 고쳐야 하는가?** 낱개 값을 받으면 그렇게 된다.

```typescript
// ❌ 「신규 회원 전용」을 더하면 부르는 곳을 모두 고친다
discountOf(coupon.ratePercent, coupon.minAmount, coupon.maxDiscount, coupon.expiresAt, amount, now);

// ✅ 규칙 함수와 테이블만 고친다
discountOf(coupon, amount, now);
```

여러 데이터가 필요하면 객체들을 이름 붙여 넘긴다(`{ member, coupon, now }`).

### 5.3 잠금·조회·없음 확인은 한 함수로 묶는다

**여러 메서드가 같은 순서로 잠그고, 읽고, 404를 던지는가?** 하나라도 순서를 바꾸거나 빠뜨리면 데드락이나 동시성 문제가 되는데, 코드에는 드러나지 않는다. 판단에 필요한 것을 한 번에 주는 함수를 만든다.

```typescript
// modules/orders/order.service.ts — 주문을 바꾸는 메서드는 모두 이 함수로 시작한다
/** 주문을 잠그고 판단에 필요한 것을 읽는다 */
async #lockOrder(orderId: number, tx: Tx) {
  const order = await this.orderRepo.findByIdForUpdate(orderId, tx);
  if (!order) throw new NotFoundError('Order', orderId);
  const lines = await this.orderRepo.findLines(orderId, tx);
  return { order, lines, now: new Date() }; // 잠금을 얻은 뒤의 시각
}
```

저장도 마찬가지다. **같은 데이터를 저장하는 곳이 한 기능 안에 여럿인가?** 상태가 바뀔 때 알림이나 이력을 남기려면 모두 고쳐야 한다. 규칙 함수가 바뀐 결과를 돌려주고, 저장은 함수 하나가 한 번만 한다.

### 5.4 원본을 남기고 합계는 계산한다

**합계나 마지막 상태만 저장하고 건별 기록을 버리는가?** 부분 환불, 정정, 내역 조회가 필요해졌을 때 지난 데이터는 되살릴 수 없다.

- 금액은 건별로 저장하고 합계는 조회할 때 더한다. 느려지면 건별 기록을 둔 채 합계를 따로 더한다
- 끝난 것은 끝난 시각과 함께 **사유**(취소·만료·완료)를 남긴다

### 5.5 중복은 「같은 이유로 바뀌는가」로 합친다

한쪽 규칙이 바뀔 때 다른 쪽도 반드시 바뀌어야 하면 합친다. 아니면 모양이 같아도 둔다. 합친 함수에 호출자별 인자와 분기가 붙기 시작하면 잘못 합친 것이다. 각자의 코드로 되돌린 뒤 다시 본다.

**두 규칙이 계산 함수 하나를 같이 쓰는가?** 한쪽만 바뀔 수 있는지 먼저 본다. 쿠폰 만료와 배송 예정일이 `daysBetween`을 같이 쓰는 것은 괜찮지만, 거기에 「휴일은 뺀다」를 넣으면 둘 다 바뀐다. 공용 함수에는 업무 규칙을 넣지 않고, 규칙은 이름이 다른 함수로 나눈다(`couponDaysLeft`, `deliveryDays`).

### 5.6 이미 여러 업무가 모인 서비스에 기능을 더할 때

**이 서비스 파일을 고치게 만드는 업무가 이미 여럿인가?** 쿠폰 발급, 사용, 대량 등록, 통계가 모두 `coupon.service.ts`에 있다면 여럿이다. 규칙을 순수 함수로 빼도 조회·권한 확인·저장 흐름이 계속 쌓이면 파일은 커지고, 업무 하나를 고칠 때 나머지를 모두 읽어야 한다.

- **이번에 더하거나 크게 고치는 업무 하나를 같은 기능 폴더의 새 서비스로 나눈다**(`coupon-import.service.ts`). 고칠 메서드가 이미 있으면 동작을 그대로 둔 채 먼저 옮기고, 그다음 고친다
- **이번 일과 관계없는 메서드는 그대로 둔다.** 한 번에 다 나누면 리뷰하기 어렵고, 무엇이 동작을 바꿨는지 알 수 없다
- **새 서비스는 업무 하나의 흐름을 권한 확인부터 저장까지 끝까지 맡는다**(쿠폰 대량 등록, 쿠폰 회수). 계산이나 검증처럼 흐름의 중간 단계만 떼어 서비스로 만들면 두 파일을 오가며 읽게 된다. 계산은 규칙 파일의 순수 함수로 뺀다
- **두 서비스가 함께 쓰는 조회와 권한 확인은 복사하지 않는다.** 저장소를 인자로 받는 함수 하나로 빼서 양쪽이 쓴다. 메서드가 하나뿐인 주입 클래스는 만들지 않는다. 두 서비스가 서로를 부르게 만들지 않는다. 「권한 확인을 같이 써서」, 「변경이 작아서」는 한 파일에 더 쌓을 이유가 아니다
- **업무가 하나면 길어도 나누지 않는다.** 필드 하나를 더하거나 조건 하나를 고치는 일로도 나누지 않는다

## 6. 결합도

- **규칙 파일이 `drizzle-orm`의 쿼리 함수, 저장소, `fastify`, HTTP 예외를 import하는가?** 필요한 값을 인자로 받는다. 테이블에서 뽑은 타입(`import type`)은 괜찮다. 규칙 함수가 받을 모양은 규칙 파일에 적는다. 저장소나 서비스 파일의 타입을 가져오면 파일끼리 서로 참조하게 된다. [lint로 막을 수 있다](architecture.md#경계를-lint로-지키기)
- **다른 기능의 테이블을 `insert`·`update`·`delete`하는가?** 그 기능의 서비스를 부른다. 저장소를 거쳐 바꿔도 같은 문제다. 자세한 기준은 [기능 사이의 호출](architecture.md#기능-사이의-호출)에 있다
- **서비스가 API 응답 모양을 돌려주는가?** 날짜는 `Date`, 금액은 숫자인 업무 값을 돌려준다. 문자열 변환과 필드 고르기는 handler와 응답 schema가 한다. 그래야 배치와 큐에서도 같은 서비스를 쓴다
- **외부 SDK의 타입과 오류가 서비스까지 올라오는가?** 감싸는 클래스 하나에서 우리 타입으로 바꾼다
- **인터페이스를 만들려는가?** 구현이 둘 이상이거나 외부 서비스를 테스트에서 바꿔 끼울 때만 만든다 ([기준](architecture.md#인터페이스는-언제-만드나))

## 7. 과한 구조

구조가 부족한 것만큼 넘치는 것도 변경 비용을 키운다. 아래는 신호가 없으면 만들지 않는다.

- **인자를 그대로 넘기기만 하는** 서비스·저장소 메서드
- **구현이 하나뿐인 인터페이스**, 쓰는 곳이 하나뿐인 추상 클래스와 제네릭
- **작은 앱의 CQRS, 헥사고날, 이벤트 버스**
- **오류마다 클래스 하나.** 클라이언트가 구분해서 처리하거나 추가 필드가 필요한 오류만 클래스로 만들고, 나머지는 `BusinessRuleError`에 설명을 넣는다
- **행을 감싼 클래스.** private 필드, getter, `restore()`를 갖추면 필드 하나를 더할 때 상태 타입·필드·생성자·getter·저장 코드를 모두 고친다. 읽기 전용 객체와 함수로 충분하다

```typescript
// ❌ 필드 하나에 다섯 군데
class Coupon {
  #usedAt: Date | null;
  private constructor(state: CouponState) { this.#usedAt = state.usedAt; /* … */ }
  static restore(state: CouponState) { return new Coupon(state); }
  get usedAt() { return this.#usedAt; }
  use(now: Date) { /* … */ this.#usedAt = now; }
}

// ✅ 테이블이 타입을 정하고, 규칙 함수가 다음 값을 돌려준다
type Coupon = Readonly<typeof coupons.$inferSelect>;

function useCoupon(coupon: Coupon, now: Date): Coupon {
  if (coupon.usedAt) throw new BusinessRuleError('Coupon is already used.');
  return { ...coupon, usedAt: now };
}
```

여러 데이터를 함께 지켜야 해서 Aggregate로 올린 기능은 예외다. 그때는 클래스가 규칙을 우회하는 변경을 막아 준다.

## 8. 원칙 간 충돌 해결

| 부딪히는 것 | 고르는 기준 |
|---|---|
| 규칙을 코드로 ↔ 동시성·성능 | 동시 요청을 막는 판정은 조건부 `UPDATE`나 제약 조건이 이긴다. 규칙 함수로도 먼저 확인해 알맞은 오류를 주고, DB가 마지막에 막는다 |
| 중복 제거 ↔ 결합도 | 같은 이유로 바뀌면 합치고, 확신이 없으면 중복을 둔다. 잘못 합친 것을 푸는 비용이 더 크다 |
| 함수 나누기 ↔ 읽는 흐름 | 뺀 함수의 이름만 읽고 넘어갈 수 있으면 나누고, 구현을 열어 봐야 하면 합쳐 둔다 |
| 기능 경계 ↔ 한 트랜잭션 | 경계를 지키면서 `tx`를 넘긴다. 외부 API가 끼면 트랜잭션을 나누고 outbox를 쓴다 |
| 이 문서의 기준 ↔ 기존 프로젝트의 방식 | 폴더·이름·오류 방식은 기존 프로젝트를 따른다. 새로 쓰는 규칙은 기존 폴더 안에서도 순수 함수로 뺀다 |

## 9. 리뷰·리팩토링 점검표

구현을 마친 뒤와 코드 리뷰 때 바뀐 코드에 묻는다. 「아니오」가 있으면 그 자리만 고친다.

- [ ] 핸들러에 쿼리와 업무 규칙이 없다
- [ ] 새 계산과 판단을 DB 없이 테스트할 수 있고, 경계값 테스트가 있다
- [ ] 저장소와 `WHERE` 조건에 숨은 업무 판단이 없다. 있다면 이유가 적혀 있다
- [ ] 같은 규칙과 상태 해석이 한곳에만 있다
- [ ] 다른 기능의 데이터를 그 기능의 서비스로 바꾼다
- [ ] 이름만 보고 예상할 수 없는 저장·삭제가 없다
- [ ] 의존성이 생성자에 모두 보이고, 서비스끼리 같은 방식으로 받는다
- [ ] 건별 금액, 끝난 사유처럼 되살릴 수 없는 정보를 버리지 않는다
- [ ] 이미 여러 업무가 모인 서비스에 새 업무의 흐름을 더 쌓지 않았다
- [ ] 전달만 하는 메서드, 구현 하나뿐인 인터페이스, 행을 감싼 클래스가 없다
- [ ] 구조를 옮긴 커밋과 동작을 바꾼 커밋이 나뉘어 있다

리팩토링은 **복잡하면서 자주 바뀌는 코드부터** 한다. 복잡해도 바뀌지 않는 코드는 둔다.

---

## Related

- [architecture.md](architecture.md) — 기능별 폴더, 3계층 예시, 기능 사이의 호출, lint 규칙
- [domain-driven-design.md](domain-driven-design.md) — 신호가 보인 기능에 쓰는 Entity·Value Object·Aggregate
- [testing.md](testing.md) — 규칙은 대역 없이, 나머지는 실제 DB로
- [error-handling.md](error-handling.md) — `AppError` 계층과 오류 분류
