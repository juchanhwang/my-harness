# Database Schema Design Guide

## Table of Contents

1. [1. Schema Design Principles](#1-schema-design-principles)
2. [2. Normalization vs Denormalization](#2-normalization-vs-denormalization)
3. [3. Relationship Patterns](#3-relationship-patterns)
4. [4. Migration Strategy (Drizzle Kit)](#4-migration-strategy-drizzle-kit)
5. [5. Connection Pooling](#5-connection-pooling)
6. [6. Transaction Isolation Levels](#6-transaction-isolation-levels)
7. [7. Schema Design Principles Summary](#7-schema-design-principles-summary)

## 1. Schema Design Principles

### Naming Conventions

* **Tables**: Plural form, snake_case — `users`, `payment_methods`, `transaction_logs`
* **Columns**: snake_case — `created_at`, `user_id`, `is_active`
* **Indexes**: `idx_{table}_{columns}` — `idx_users_email`, `idx_orders_user_id_status`
* **Foreign keys**: `fk_{table}_{ref_table}` — `fk_orders_users`
* **Unique constraints**: `uq_{table}_{columns}` — `uq_users_email`

### Required Column Pattern

Common columns included in all tables:

```typescript
// Drizzle ORM common columns
import { timestamp, integer } from 'drizzle-orm/pg-core';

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

export const withId = {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
};
```

**Identity column > Serial**: PostgreSQL now recommends `GENERATED ALWAYS AS IDENTITY`. Drizzle supports this approach.

## 2. Normalization vs Denormalization

### Normalization First

* **Apply 3NF (Third Normal Form) by default** — ensures data integrity
* **Consider denormalization only after measuring read performance issues**

### When Denormalization Makes Sense

* **Read-heavy scenarios** (95%+ read operations)
* **Measurable JOIN costs** (verified via EXPLAIN ANALYZE)
* **Rarely-changing data** (country codes, category codes, etc.)

```typescript
// Normalized structure
const orders = pgTable('orders', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  userId: integer('user_id').notNull().references(() => users.id),
  status: varchar('status', { length: 20 }).notNull(),
  ...withTimestamps,
});
```

```typescript
// Denormalized: replicate frequently queried user name in orders
// ⚠️ Must measure performance first. Requires synchronization on name changes.
const orders = pgTable('orders', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  userId: integer('user_id').notNull().references(() => users.id),
  userName: varchar('user_name', { length: 100 }).notNull(), // denormalized
  status: varchar('status', { length: 20 }).notNull(),
  ...withTimestamps,
});
```

## 3. Relationship Patterns

### One-to-Many (1:N)

```typescript
// users (1) → orders (N)
const users = pgTable('users', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  email: varchar('email', { length: 320 }).notNull(),
  name: varchar('name', { length: 100 }).notNull(),
  ...withTimestamps,
  ...withSoftDelete,
}, (table) => [
  // Unique among live rows only — a plain .unique() blocks re-signup after soft delete
  uniqueIndex('uq_users_email').on(table.email).where(sql`deleted_at IS NULL`),
]);

const orders = pgTable('orders', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  userId: integer('user_id')
    .notNull()
    // restrict: 'cascade' would erase order history when a user row is deleted
    .references(() => users.id, { onDelete: 'restrict' }),
  totalAmount: integer('total_amount').notNull(),
  status: varchar('status', { length: 20 }).notNull().default('draft'),
  ...withTimestamps,
}, (table) => [
  index('idx_orders_user_id').on(table.userId),
  index('idx_orders_status').on(table.status),
]);
```

### Many-to-Many (N:M)

Uses a join table. Include additional attributes in the join table if needed.

```typescript
// users ↔ roles (N:M)
const roles = pgTable('roles', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  name: varchar('name', { length: 50 }).notNull().unique(),
  description: text('description'),
});

const userRoles = pgTable('user_roles', {
  userId: integer('user_id')
    .notNull()
    .references(() => users.id, { onDelete: 'cascade' }),
  roleId: integer('role_id')
    .notNull()
    .references(() => roles.id, { onDelete: 'cascade' }),
  assignedAt: timestamp('assigned_at', { withTimezone: true }).defaultNow().notNull(),
  assignedBy: integer('assigned_by').references(() => users.id),
}, (table) => [
  primaryKey({ columns: [table.userId, table.roleId] }),
  index('idx_user_roles_role_id').on(table.roleId),
]);
```

### Self-referencing (Tree Structure)

```typescript
// Category tree
const categories = pgTable('categories', {
  id: integer('id').primaryKey().generatedAlwaysAsIdentity(),
  name: varchar('name', { length: 100 }).notNull(),
  parentId: integer('parent_id').references((): AnyPgColumn => categories.id),
  depth: integer('depth').notNull().default(0),
  ...withTimestamps,
}, (table) => [
  index('idx_categories_parent_id').on(table.parentId),
]);
```

## 4. Migration Strategy (Drizzle Kit)

### Development Phase Strategies

**Early development (schema changes frequently)**:

```bash
# Reset the LOCAL database and create one clean migration
dropdb app_dev && createdb app_dev   # drizzle-kit drop only deletes files, not tables
# Remove the ./drizzle folder (SQL + meta), then:
npx drizzle-kit generate  # Create new base migration
npx drizzle-kit migrate   # Apply
```

⚠️ Never remove or rewrite migrations already applied to a shared or production database — add a new one instead.

**After stabilization (post-production)**:

```bash
# Generate only incremental migrations
npx drizzle-kit generate  # Create migration for changes only
# Review migration SQL
cat drizzle/XXXX_migration_name.sql
# Apply
npx drizzle-kit migrate
```

### Migration Safety Rules

1. **Adding nullable or constant-default columns is safe** — but a volatile default (`gen_random_uuid()`), identity, or `STORED` generated column **rewrites the whole table under an exclusive lock**. On large tables: plain nullable column → backfill in batches → add the constraint
2. **Deleting columns is risky** — Remove code references first → delete in next deployment
3. **Type changes are very risky** — Add new column → migrate data → delete old column
4. **Adding indexes uses `CONCURRENTLY`** — Prevents locks on large tables
5. **Set `lock_timeout` for DDL** — An `ALTER TABLE` waiting for its lock blocks every later query on the table. Put `SET LOCAL lock_timeout = '5s';` first in the migration and rerun if it fails
6. **Add constraints in two steps** — `NOT VALID`, then `VALIDATE CONSTRAINT` in a later migration (FK, CHECK; `NOT NULL` too since PostgreSQL 18)

```sql
-- ⚠️ In production, run this in a separate script, NOT in a Drizzle migration: the migrator wraps
-- everything in one transaction, where it fails with 25001 (index().concurrently() included)
CREATE INDEX CONCURRENTLY idx_orders_created_at ON orders (created_at);

-- A failed build leaves an INVALID index that still slows writes: find it, drop it, retry
SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid;
DROP INDEX CONCURRENTLY idx_orders_created_at;
```

Then declare the index in the schema and edit the generated SQL to `CREATE INDEX IF NOT EXISTS`, so new environments get it too.

### Project Migration Workflow

```
1. Modify schema.ts
2. npx drizzle-kit generate → generates migration SQL
3. Review generated SQL
4. Include migration file in PR
5. On main merge, CI/CD executes db:migrate
```

⚠️ **Never use `db:push`** — `.env` could point to production database.

## 5. Connection Pooling

### pg Pool Configuration

```typescript
import { drizzle } from 'drizzle-orm/node-postgres';
import { Pool } from 'pg';

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
  max: 20,                    // Max connections
  min: 5,                     // Min maintained connections
  idleTimeoutMillis: 30_000,  // Release idle connections (30s)
  connectionTimeoutMillis: 5_000,  // Connection acquisition timeout
  maxUses: 7500,              // Reuse limit (prevent memory leaks)
});

// Monitor pool events — without an 'error' listener, a dropped idle connection crashes the process
pool.on('error', (err) => {
  console.error('Unexpected pool error', err.message);
});

pool.on('connect', () => {
  console.log('New client connected');
});

export const db = drizzle(pool, { schema });
```

### Connection Count Calculation

```
Optimal connections = (cores * 2) + valid disk count
- 4-core server: (4 * 2) + 1 = 9-10   ← total active queries across ALL instances
- instances × pool max < max_connections − reserve (admin, migrations, monitoring, rolling deploy overlap)
```

### External Connection Pooler (PgBouncer / Neon)

Connection pooler is essential in serverless (Railway, Vercel):

* **Neon**: built-in connection pooling (use pooler endpoint)
* **Supabase**: shared pooler is Supavisor (port 5432 session, 6543 transaction mode); paid plans also offer a dedicated PgBouncer
* **Self-hosted**: place PgBouncer in front

In **transaction mode** the server connection changes between transactions, so session advisory locks, `LISTEN`, and plain `SET` do not work (use `SET LOCAL`). Named prepared statements need PgBouncer 1.21+; Supavisor does not support them in this mode. Run migrations over a direct or session-mode connection.

## 6. Transaction Isolation Levels

### PostgreSQL Default: Read Committed

```typescript
// Drizzle transaction
await db.transaction(async (tx) => {
  // The condition and the update are one statement, so concurrent withdrawals cannot overdraw
  const [updated] = await tx.update(accounts)
    .set({ balance: sql`${accounts.balance} - ${amount}` })
    .where(and(eq(accounts.userId, userId), gte(accounts.balance, amount)))
    .returning({ id: accounts.id });
  if (!updated) throw new BusinessRuleError('Insufficient balance.'); // rolls back
  await tx.insert(transactions).values({
    userId,
    amount: -amount,
    type: 'withdrawal',
  });
});
```

### Isolation Levels Comparison

| Level              | Dirty Read | Non-repeatable Read | Phantom Read | Use Case                    |
| ------------------ | ---------- | ------------------- | ------------ | --------------------------- |
| Read Uncommitted   | ❌ (same as Read Committed in PostgreSQL) | Possible | Possible | Not useful                  |
| **Read Committed** | ❌          | Possible            | Possible     | **Default, suitable for most** |
| Repeatable Read    | ❌          | ❌                   | ❌ (PostgreSQL) | Consistent multi-query reads (reports) |
| Serializable       | ❌          | ❌                   | ❌            | Rules spanning several rows (write skew) |

PostgreSQL's Repeatable Read is **Snapshot Isolation**: no phantoms, but write skew is still possible. Serializable adds SSI, which detects it. ([docs](https://www.postgresql.org/docs/current/transaction-iso.html))

Both abort conflicting transactions with `40001`, **sometimes only at COMMIT**. Retry the whole transaction, or races just become 500 errors.

```typescript
async function withRetry<T>(run: () => Promise<T>, maxAttempts = 3): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await run();
    } catch (err) {
      const code = pgErrorCode(err) ?? ''; // reads err.cause.code — see drizzle-orm.md
      // serialization failure, deadlock
      if (!['40001', '40P01'].includes(code) || attempt >= maxAttempts) throw err;
      await new Promise((r) => setTimeout(r, Math.random() * 50 * 2 ** attempt));
    }
  }
}

// run() may execute several times: re-read everything inside, no external calls
await withRetry(() =>
  db.transaction(async (tx) => { await closeShift(tx, shiftId); }, { isolationLevel: 'serializable' }),
);
```

### Pessimistic Locking Pattern

```typescript
// SELECT ... FOR UPDATE locks the row
await db.transaction(async (tx) => {
  // Other transactions cannot modify this row
  const [account] = await tx
    .select()
    .from(accounts)
    .where(and(eq(accounts.id, accountId), eq(accounts.userId, userId))) // ownership
    .for('update');

  if (!account) throw new NotFoundError('Account', accountId);
  if (account.balance < amount) {
    throw new InsufficientBalanceError(account.balance, amount);
  }

  await tx.update(accounts)
    .set({ balance: account.balance - amount })
    .where(eq(accounts.id, accountId));
});
```

### Transaction Scope Minimization

```typescript
// ❌ External API call inside transaction — holds locks long
await db.transaction(async (tx) => {
  await tx.update(orders).set({ status: 'submitted' }).where(eq(orders.id, orderId));
  await externalPaymentApi.charge(amount); // Slow external call!
  await tx.update(orders).set({ status: 'paid' }).where(eq(orders.id, orderId));
});

// ✅ Move external call outside transaction, and record the attempt BEFORE calling.
const [payment] = await db.insert(payments) // committed first: a crash leaves a row to reconcile
  .values({ orderId, amount, status: 'pending' })
  .returning({ id: payments.id });

// On timeout the result is unknown: keep 'pending' and retry with the same key (Stripe may drop keys after 24h)
const result = await externalPaymentApi.charge(amount, { idempotencyKey: `payment-${payment.id}` });

await db.transaction(async (tx) => {
  await tx.update(payments)
    .set({ status: result.success ? 'completed' : 'failed' })
    .where(eq(payments.id, payment.id)); // without where, every row changes
  // A failed payment leaves the order 'submitted', so the user can pay again
  if (result.success) await tx.update(orders).set({ status: 'paid' }).where(eq(orders.id, orderId));
});
```

> Full flow with duplicate-request handling: [distributed-systems.md](distributed-systems.md#idempotency-설계)

## 7. Schema Design Principles Summary

1. **Use identity columns** — Use `GENERATED ALWAYS AS IDENTITY` instead of serial
2. **Timezone-aware timestamps** — Use `timestamp with time zone`
3. **Soft delete by default** — Use `deleted_at`, filter `deleted_at IS NULL` in every read, and use `onDelete: 'restrict'` for history tables
4. **Index based on query patterns** — Index all WHERE, JOIN, ORDER BY columns
5. **Use FK constraints actively** — Guarantee data integrity at database level
6. **Code review migrations** — Accidental DROP TABLE = disaster
7. **Minimize transaction scope** — Only what's needed; keep external calls outside

---

## Related

- [postgresql.md](postgresql.md) — PostgreSQL-specific features·indexing
- [drizzle-orm.md](drizzle-orm.md) — Drizzle ORM schema·query builder
- [data-patterns.md](data-patterns.md) — Event Sourcing·CQRS patterns
- [performance.md](performance.md) — Query profiling·connection pool sizing
