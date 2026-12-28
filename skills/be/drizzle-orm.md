# Drizzle ORM

## 목차

1. [철학](#1-철학)
2. [Schema 정의 패턴](#2-schema-정의-패턴)
3. [Relation 설계](#3-relation-설계)
4. [Migration Workflow](#4-migration-workflow)
5. [Query Builder vs Raw SQL](#5-query-builder-vs-raw-sql)
6. [핵심 원칙 요약](#6-핵심-원칙-요약)

## 1. 철학

Drizzle ORM is **"SQL을 아는 개발자를 위한 ORM"** with these key characteristics:

* **Type-safe**: TypeScript 타입이 스키마에서 자동 추론
* **SQL-like**: SQL 문법과 1:1 대응되는 API (`select`, `where`, `join`, `groupBy`)
* **Zero abstraction cost**: 생성되는 SQL이 예측 가능
* **Code-first**: TypeScript 스키마가 source of truth
* **No codegen**: Prisma처럼 별도 generate 단계 없음

## 2. Schema 정의 패턴

### 도메인 기반 파일 분리

```
src/db/
  schema/
    user.ts          # users, userProfiles 테이블
    order.ts         # orders, orderItems 테이블
    product.ts       # products, categories 테이블
    index.ts         # 모든 스키마 re-export
  types.ts           # DrizzleDB, Tx, DbExecutor 타입
  index.ts           # DB 인스턴스 (drizzle 초기화)
  seed.ts            # 시드 데이터
drizzle/             # Drizzle Kit 생성 SQL (프로젝트 루트, drizzle-kit 기본값)
```

### 공통 컬럼 재사용

```typescript
// schema/common.ts
import { timestamp, integer } from 'drizzle-orm/pg-core';

export const withId = {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
};

export const withTimestamps = {
  createdAt: timestamp('created_at', { withTimezone: true }).defaultNow().notNull(),
  updatedAt: timestamp('updated_at', { withTimezone: true })
    .defaultNow()
    .notNull()
    .$onUpdateFn(() => new Date()),
};

export const withSoftDelete = {
  deletedAt: timestamp('deleted_at', { withTimezone: true }),
};
```

### 테이블 정의

```typescript
// schema/user.ts
import { pgTable, varchar, text, boolean, index, uniqueIndex } from 'drizzle-orm/pg-core';
import { relations, sql } from 'drizzle-orm';
import { withId, withTimestamps, withSoftDelete } from './common.js';
import { orders } from './order.js';

export const users = pgTable('users', {
  ...withId,
  email: varchar('email', { length: 320 }).notNull(),
  name: varchar('name', { length: 100 }).notNull(),
  passwordHash: text('password_hash').notNull(),
  // 인증이 읽는 권한. 가입·수정 요청 본문으로는 받지 않는다
  role: varchar('role', { length: 20, enum: ['user', 'admin', 'super_admin'] }).notNull().default('user'),
  isActive: boolean('is_active').notNull().default(true),
  ...withTimestamps,
  ...withSoftDelete,
}, (table) => [
  uniqueIndex('uq_users_email').on(table.email).where(sql`deleted_at IS NULL`),
  index('idx_users_is_active').on(table.isActive),
]);

export const usersRelations = relations(users, ({ many }) => ({
  orders: many(orders),
}));
```

### Enum 타입

```typescript
import { pgEnum } from 'drizzle-orm/pg-core';

export const orderStatusEnum = pgEnum('order_status', [
  'draft',
  'submitted',
  'paid',
  'cancelled',
]);

export const orders = pgTable('orders', {
  ...withId,
  userId: integer('user_id').notNull().references(() => users.id, { onDelete: 'restrict' }),
  status: orderStatusEnum('status').notNull().default('draft'),
  totalAmount: integer('total_amount').notNull(),
  ...withTimestamps,
});
```

## 3. Relation 설계

Relations는 **쿼리 API를 위한 매핑**이다. DB에 FK를 생성하지 않는다 (`.references()`가 FK 담당).

```typescript
// schema/order.ts
import { relations } from 'drizzle-orm';

export const ordersRelations = relations(orders, ({ one, many }) => ({
  user: one(users, {
    fields: [orders.userId],
    references: [users.id],
  }),
  items: many(orderItems),
}));

export const orderItemsRelations = relations(orderItems, ({ one }) => ({
  order: one(orders, {
    fields: [orderItems.orderId],
    references: [orders.id],
  }),
  product: one(products, {
    fields: [orderItems.productId],
    references: [products.id],
  }),
}));
```

### 중앙 export

```typescript
// schema/index.ts
export * from './user.js';
export * from './order.js';
export * from './product.js';
// relations도 export 해야 db.query API가 작동한다
```

### DB 인스턴스

```typescript
// db/types.ts — 인스턴스를 import하지 않으므로 URL을 주입해 plugin 안에서 만든 db에도 쓸 수 있다
import type { NodePgDatabase } from 'drizzle-orm/node-postgres';
import type * as schema from './schema/index.js';

export type DrizzleDB = NodePgDatabase<typeof schema>;
// 트랜잭션을 인자로 받는 함수의 타입: async function save(tx: Tx) { … }
export type Tx = Parameters<Parameters<DrizzleDB['transaction']>[0]>[0];
// db와 tx를 모두 받는 함수의 타입
export type DbExecutor = Pick<DrizzleDB, 'select' | 'insert' | 'update' | 'delete'>;
```

```typescript
// db/index.ts — Fastify라면 모듈 전역 대신 plugin에서 만든다 (fastify/resilience.md 「onClose Hook」)
import { drizzle } from 'drizzle-orm/node-postgres';
import { Pool } from 'pg';
import * as schema from './schema/index.js';
import type { DrizzleDB } from './types.js';

// pool 크기·타임아웃 등 전체 옵션은 database.md 「5. Connection Pooling」
export const pool = new Pool({ connectionString: process.env.DATABASE_URL });
// 리스너가 없으면 유휴 연결이 끊길 때 프로세스가 죽는다
pool.on('error', (err) => console.error('Unexpected pool error', err.message));

export const db: DrizzleDB = drizzle(pool, { schema });
```

> 이 문서의 예시는 1.0 이전 API다. 설치된 버전이 1.0 이상이면 `relations()`는 `defineRelations()`로, `db.query`의 `where: eq(…)`는 객체 형식(`where: { id }`)으로, `drizzle(pool, { schema })`는 `drizzle({ client: pool, relations })`로 바뀐다. ([변경 안내](https://orm.drizzle.team/docs/relations-v1-v2))

### DB 오류 코드 읽기

Drizzle은 드라이버 오류를 `DrizzleQueryError`로 감싼다. PostgreSQL 오류 코드는 `err.code`가 아니라 **`err.cause.code`**에 있다. `err.message`에는 쿼리의 파라미터 값이 들어 있으므로 그대로 로그나 응답에 내보내지 않는다.

```typescript
// db/errors.ts
import { DrizzleQueryError } from 'drizzle-orm';
import { DatabaseError } from 'pg';

/** PostgreSQL 오류 코드. DB 오류가 아니면 undefined */
export function pgErrorCode(err: unknown): string | undefined {
  const cause = err instanceof DrizzleQueryError ? err.cause : err;
  return cause instanceof DatabaseError ? cause.code : undefined;
}

// 23505 unique 위반 · 23503 FK 위반 · 40001 직렬화 실패 · 40P01 deadlock · 55P03 lock_timeout
```

## 4. Migration Workflow

```bash
# 1. 스키마 변경 후 migration 생성
npx drizzle-kit generate

# 2. 생성된 SQL 확인
cat drizzle/0001_xxx.sql

# 3. 개발 DB에 적용
npx drizzle-kit migrate

# 4. drizzle.config.ts
```

```typescript
// drizzle.config.ts
import { defineConfig } from 'drizzle-kit';

export default defineConfig({
  schema: './src/db/schema/index.ts',
  out: './drizzle',
  dialect: 'postgresql',
  dbCredentials: {
    url: process.env.DATABASE_URL!,
  },
  verbose: true,
  strict: true,
});
```

### CI/CD에서 migration

```json
// package.json
{
  "scripts": {
    "db:generate": "drizzle-kit generate",
    "db:migrate": "drizzle-kit migrate",
    "db:studio": "drizzle-kit studio"
  }
}
```

## 5. Query Builder vs Raw SQL

### Query Builder (대부분의 경우)

```typescript
// SELECT with WHERE
const activeUsers = await db
  .select({
    id: users.id,
    email: users.email,
    name: users.name,
  })
  .from(users)
  .where(and(
    eq(users.isActive, true),
    isNull(users.deletedAt),
  ))
  .orderBy(desc(users.createdAt))
  .limit(20);

// JOIN
const ordersWithUser = await db
  .select({
    orderId: orders.id,
    status: orders.status,
    userName: users.name,
  })
  .from(orders)
  .innerJoin(users, eq(orders.userId, users.id))
  .where(eq(orders.status, 'submitted'));

// INSERT returning — 필요한 컬럼만. 인자 없는 returning()은 passwordHash까지 돌려준다
const [newUser] = await db
  .insert(users)
  .values({ email, name, passwordHash })
  .returning({ id: users.id, email: users.email, name: users.name });

// UPDATE — where를 빠뜨리면 모든 행이 바뀐다 (updatedAt은 $onUpdateFn이 채운다)
await db
  .update(users)
  .set({ isActive: false })
  .where(eq(users.id, userId));

// 삭제는 기본이 soft delete
await db
  .update(users)
  .set({ deletedAt: new Date() })
  .where(eq(users.id, userId));

// DELETE — 만료된 키처럼 남길 필요가 없는 데이터에만
await db
  .delete(idempotencyKeys)
  .where(lt(idempotencyKeys.expiresAt, new Date()));
```

### Relational Query API (중첩 데이터)

```typescript
// 유저와 주문 목록을 함께 조회
const userWithOrders = await db.query.users.findFirst({
  columns: { id: true, email: true, name: true }, // 지정하지 않으면 passwordHash까지 모두 읽는다
  where: and(eq(users.id, userId), isNull(users.deletedAt)),
  with: {
    orders: {
      where: eq(orders.status, 'paid'),
      orderBy: [desc(orders.createdAt)],
      limit: 10,
      with: {
        items: {
          with: { product: true },
        },
      },
    },
  },
});
```

### Raw SQL (복잡한 쿼리)

`db.execute()`의 결과는 node-postgres에서 배열이 아니라 `{ rows, rowCount, … }`다(`const [row] = await db.execute(…)`는 실행 오류). 제네릭은 타입 단언일 뿐 값을 변환하지 않는다. `COUNT`·`SUM`·`RANK`(bigint·numeric)와 날짜는 **문자열**로 온다.

```typescript
// 집계, 서브쿼리, 윈도우 함수 등
const { rows: topCustomers } = await db.execute<{
  id: number;
  name: string;
  order_count: number;
  total_spent: string;
  rank: string;
}>(sql`
  SELECT
    u.id,
    u.name,
    COUNT(o.id)::int as order_count,
    SUM(o.total_amount) as total_spent,
    RANK() OVER (ORDER BY SUM(o.total_amount) DESC) as rank
  FROM users u
  JOIN orders o ON u.id = o.user_id
  WHERE o.status = 'paid'
    AND o.created_at >= ${startDate}
  GROUP BY u.id, u.name
  HAVING COUNT(o.id) >= 5
  ORDER BY total_spent DESC
  LIMIT ${limit}
`);
```

### Validation with drizzle-zod

```typescript
import { createInsertSchema, createSelectSchema } from 'drizzle-zod';
import { z } from 'zod';

export const insertUserSchema = createInsertSchema(users, {
  email: (schema) => schema.regex(z.regexes.email, 'Invalid email'), // 콜백이라 컬럼의 길이·nullability가 유지된다
  name: (schema) => schema.min(2).max(100),
}).omit({ createdAt: true, updatedAt: true, deletedAt: true });
// id는 GENERATED ALWAYS라 insert 스키마에 처음부터 없다 — omit에 넣으면 실행 시 예외가 난다

// 요청 본문은 받을 필드만 고른다. insertUserSchema를 그대로 쓰면 role·passwordHash까지 받는다
export const createUserBodySchema = insertUserSchema.pick({ email: true, name: true });

// 응답 스키마도 내보낼 필드만 고른다. omit으로 빼면 나중에 추가한 민감한 컬럼이 응답에 그대로 나간다
export const selectUserSchema = createSelectSchema(users).pick({
  id: true,
  email: true,
  name: true,
  createdAt: true,
});

export type InsertUser = z.infer<typeof insertUserSchema>;
export type SelectUser = z.infer<typeof selectUserSchema>;
```

## 6. 핵심 원칙 요약

1. **스키마가 source of truth** — TypeScript 스키마에서 migration, 타입, validation 모두 파생
2. **도메인별 파일 분리** — 단일 schema.ts는 규모가 커지면 유지보수 불가
3. **Relations와 FK는 별개** — `.references()`는 DB FK, `relations()`은 쿼리 매핑
4. **Query builder 우선, raw SQL 보조** — 복잡한 집계/윈도우 함수만 raw SQL
5. **drizzle-zod로 validation 동기화** — 스키마 변경 시 validation도 자동 업데이트
6. **공통 컬럼은 composition** — 상속 대신 spread로 재사용

---

## Related

- [database.md](database.md) — Transaction·Connection Pool
- [postgresql.md](postgresql.md) — PostgreSQL 고유 기능과 Drizzle 매핑
- [data-patterns.md](data-patterns.md) — Drizzle 기반 Event Store
- [testing.md](testing.md) — Drizzle 테스트 세팅
