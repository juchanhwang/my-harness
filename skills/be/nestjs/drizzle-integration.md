# NestJS + Drizzle ORM Integration

> 이 파일은 **NestJS + Drizzle ORM** 통합 구현을 다룬다. 요청 검증 pipe 외에는 NestJS 11도 같다.
> Drizzle schema 정의, relation, query builder 기본 사용법은 [../drizzle-orm.md](../drizzle-orm.md)에 정식 정의가 있다. Transaction isolation level, connection pooling, migration 전략은 [../database.md](../database.md)를 참조하라.

## 목차

1. [통합 전략 개요](#통합-전략-개요)
2. [Drizzle Module 구현](#drizzle-module-구현)
3. [`DATABASE_CONNECTION` 토큰 주입](#database_connection-토큰-주입)
4. [Repository 패턴](#repository-패턴)
5. [Transaction 기본 사용](#transaction-기본-사용)
6. [Transaction Propagation via CLS](#transaction-propagation-via-cls)
7. [Connection Pool 설정](#connection-pool-설정)
8. [Migration Workflow (drizzle-kit)](#migration-workflow-drizzle-kit)
9. [`drizzle-zod`로 DTO/Schema 공유](#drizzle-zod로-dtoschema-공유)
10. [안티패턴](#안티패턴)
11. [Related](#related)
12. [References](#references-공식-문서)

> **Drizzle schema 정의, 쿼리 빌더, relation API, raw SQL 사용 기준**은 [../drizzle-orm.md](../drizzle-orm.md)에 정식 정의가 있다.
> **Transaction isolation level 선택 기준**은 [../database.md#6-transaction-isolation-levels](../database.md#6-transaction-isolation-levels)에 있다.
> 이 파일은 **NestJS DI 컨테이너와 Drizzle의 통합**에 집중한다.

## 통합 전략 개요

> **공식 패키지**: NestJS 공식 문서에 [Drizzle 페이지](https://docs.nestjs.com/data/drizzle)와 `@nestjs/drizzle` 패키지가 있다. 이 패키지는 아래 「Drizzle Module 구현」의 연결 등록과 종료를 대신하고, Repository와 트랜잭션을 다루는 방식은 이 문서와 같다. 나온 지 얼마 안 된 패키지라 API가 바뀔 수 있으므로 이 문서는 [Custom Providers](https://docs.nestjs.com/fundamentals/custom-providers)로 직접 등록하는 예시를 둔다. 프로젝트가 이미 공식 패키지를 쓰면 그 방식을 따르고, 새로 도입할 때는 공식 페이지에서 현재 API와 지원 버전을 확인한다.

NestJS에서 Drizzle을 통합하는 두 가지 접근:

1. **Direct connection 주입** — `DATABASE_CONNECTION` 토큰으로 Drizzle 인스턴스를 주입. 단순하고 명확.
2. **Repository 추상화** — Drizzle을 repository class 안에 숨기고 도메인 서비스는 repository만 주입. 테스트 용이.

이 문서는 **두 패턴을 함께 사용**하는 것을 권장한다. Drizzle 인스턴스는 한 곳(`DatabaseModule`)에만 있고, 도메인 레벨에서는 repository를 사용한다.

## Drizzle Module 구현

### Token 정의

```typescript
// src/core/database/database.tokens.ts
export const DATABASE_CONNECTION = Symbol('DATABASE_CONNECTION');
export const DATABASE_POOL = Symbol('DATABASE_POOL');
```

```typescript
// src/core/database/database.types.ts
import type { NodePgDatabase } from 'drizzle-orm/node-postgres';
import type * as schema from './schema';

export type Database = NodePgDatabase<typeof schema>;
```

### Module 구현 (`@Global()` + async factory)

```typescript
// src/core/database/database.module.ts
import { Global, Logger, Module } from '@nestjs/common';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { drizzle } from 'drizzle-orm/node-postgres';
import { Pool } from 'pg';
import { DATABASE_CONNECTION, DATABASE_POOL } from './database.tokens';
import type { Database } from './database.types';
import { PoolLifecycleService } from './pool-lifecycle.service';
import * as schema from './schema';

@Global()
@Module({
  imports: [ConfigModule],
  providers: [
    {
      provide: DATABASE_POOL,
      useFactory: (config: ConfigService): Pool => {
        const pool = new Pool({
          connectionString: config.getOrThrow<string>('DATABASE_URL'),
          max: 10, // 나머지 옵션은 아래 「Connection Pool 설정」
          idleTimeoutMillis: 30_000,
          connectionTimeoutMillis: 5_000,
        });
        // listener가 없으면 유휴 연결이 끊길 때 프로세스가 죽는다
        const logger = new Logger('DatabasePool');
        pool.on('error', (err) => logger.error({ err }, 'Idle database client error'));
        return pool;
      },
      inject: [ConfigService],
    },
    {
      provide: DATABASE_CONNECTION,
      useFactory: (pool: Pool): Database => drizzle(pool, { schema }),
      inject: [DATABASE_POOL],
    },
    PoolLifecycleService,
  ],
  exports: [DATABASE_CONNECTION, DATABASE_POOL],
})
export class DatabaseModule {}
```

> **Note on module class hooks**: `@Module` 클래스도 `constructor`로 자기 모듈의 provider를 주입받고 lifecycle hook을 구현할 수 있다. 다만 lifecycle 관리는 별도 `@Injectable` 서비스로 분리하는 것이 깔끔하다. 아래 `PoolLifecycleService` 참조.

### Pool 종료 Service

```typescript
// src/core/database/pool-lifecycle.service.ts
import { Injectable, OnApplicationShutdown, Logger, Inject } from '@nestjs/common';
import type { Pool } from 'pg';
import { DATABASE_POOL } from './database.tokens';

@Injectable()
export class PoolLifecycleService implements OnApplicationShutdown {
  private readonly logger = new Logger(PoolLifecycleService.name);

  constructor(@Inject(DATABASE_POOL) private readonly pool: Pool) {}

  async onApplicationShutdown(signal?: string): Promise<void> {
    this.logger.log({ signal }, 'Closing database pool...');
    await this.pool.end();
    this.logger.log('Database pool closed');
  }
}
```

위 `DatabaseModule`의 `providers`에 등록되어 있어야 한다. `onModuleDestroy`가 아니라 `onApplicationShutdown`에서 닫아야 처리 중인 요청과 job이 DB를 끝까지 쓸 수 있다.

> **중요**: `app.enableShutdownHooks()`가 호출되어야 `onApplicationShutdown`이 실행된다 ([./lifecycle-shutdown.md](./lifecycle-shutdown.md)).

## `DATABASE_CONNECTION` 토큰 주입

Service에서 Drizzle 인스턴스 주입:

```typescript
// src/modules/users/users.service.ts
import { Inject, Injectable } from '@nestjs/common';
import { eq } from 'drizzle-orm';
import { DATABASE_CONNECTION } from '../../core/database/database.tokens';
import type { Database } from '../../core/database/database.types';
import { users } from '../../core/database/schema';

@Injectable()
export class UsersService {
  constructor(@Inject(DATABASE_CONNECTION) private readonly db: Database) {}

  async findById(id: string) {
    const [user] = await this.db.select().from(users).where(eq(users.id, id)).limit(1);
    return user ?? null;
  }
}
```

`NodePgDatabase<typeof schema>`로 타입을 고정하면 `db.query.users.findMany()` 같은 relational query API가 type-safe하게 동작한다.

## Repository 패턴

도메인 service가 Drizzle을 직접 다루면 테스트가 어렵고 SRP 위반이다. Repository로 한 겹 감싼다.

```typescript
// src/modules/users/users.repository.ts
import { Inject, Injectable } from '@nestjs/common';
import { eq } from 'drizzle-orm';
import { DATABASE_CONNECTION } from '../../core/database/database.tokens';
import type { Database } from '../../core/database/database.types';
import { users } from '../../core/database/schema';

export type User = typeof users.$inferSelect;
export type NewUser = typeof users.$inferInsert;

@Injectable()
export class UsersRepository {
  constructor(@Inject(DATABASE_CONNECTION) private readonly db: Database) {}

  async findById(id: string): Promise<User | null> {
    const [user] = await this.db
      .select()
      .from(users)
      .where(eq(users.id, id))
      .limit(1);
    return user ?? null;
  }

  async findByEmail(email: string): Promise<User | null> {
    const [user] = await this.db
      .select()
      .from(users)
      .where(eq(users.email, email))
      .limit(1);
    return user ?? null;
  }

  async create(data: NewUser): Promise<User> {
    const [created] = await this.db.insert(users).values(data).returning();
    if (!created) {
      throw new Error('Insert returned no rows');
    }
    return created;
  }
}
```

```typescript
// src/modules/users/users.module.ts
import { Module } from '@nestjs/common';
import { UsersController } from './users.controller';
import { UsersService } from './users.service';
import { UsersRepository } from './users.repository';

@Module({
  controllers: [UsersController],
  providers: [UsersService, UsersRepository],
  exports: [UsersService],
})
export class UsersModule {}
```

> `DatabaseModule`이 `@Global()`이므로 `UsersModule.imports`에 포함할 필요 없다. 전역 토큰으로 `@Inject(DATABASE_CONNECTION)` 주입이 바로 동작한다.

## Transaction 기본 사용

Drizzle의 `transaction()` 메서드는 callback을 받고, 내부에서 같은 인터페이스의 `tx` 객체를 제공한다 ([../drizzle-orm.md](../drizzle-orm.md) 참조). 트랜잭션은 여는 service가 `tx`를 마지막 인자로 넘긴다.

```typescript
// src/core/database/database.types.ts에 추가
export type Tx = Parameters<Parameters<Database['transaction']>[0]>[0];
export type DbExecutor = Pick<Database, 'select' | 'insert' | 'update' | 'delete'>;
```

```typescript
// src/modules/orders/orders.service.ts
@Injectable()
export class OrdersService {
  constructor(
    @Inject(DATABASE_CONNECTION) private readonly db: Database,
    private readonly ordersRepo: OrdersRepository,
    private readonly usersService: UsersService, // UsersModule이 export한 service
  ) {}

  // userId는 guard가 채운 user.id, amount는 서버가 상품 가격으로 계산한 값
  async createOrder(userId: string, amount: number): Promise<Order> {
    return this.db.transaction(async (tx) => {
      const order = await this.ordersRepo.create({ userId, amount, status: 'draft' }, tx);
      await this.usersService.addSpent(userId, amount, tx); // 회원 데이터는 회원 기능만 바꾼다
      return order;
    });
  }
}
```

```typescript
// src/modules/users/users.service.ts
async addSpent(userId: string, amount: number, tx: Tx): Promise<void> {
  const updated = await this.usersRepo.incrementSpent(userId, amount, tx);
  if (!updated) throw new NotFoundError('User', userId); // 주문까지 함께 취소된다
}

// src/modules/users/users.repository.ts
async incrementSpent(id: string, amount: number, executor: DbExecutor = this.db): Promise<boolean> {
  const updated = await executor
    .update(users)
    .set({ totalSpent: sql`${users.totalSpent} + ${amount}` })
    .where(eq(users.id, id))
    .returning({ id: users.id });
  return updated.length > 0;
}

// src/modules/orders/orders.repository.ts
async create(data: NewOrder, executor: DbExecutor = this.db): Promise<Order> {
  const [created] = await executor.insert(orders).values(data).returning();
  return created!;
}
```

트랜잭션 밖에서 부르면 안 되는 메서드는 `Tx`를, 단독으로 불러도 되는 메서드는 기본값이 있는 `DbExecutor`를 받는다. **`tx`를 빠뜨린 호출은 오류 없이 별도 연결로 commit된다.** `Tx`를 필수로 받으면 빠뜨렸을 때 컴파일이 실패한다.

### Isolation Level 명시

```typescript
await this.db.transaction(
  async (tx) => {
    // ...
  },
  {
    isolationLevel: 'serializable', // PostgreSQL: 'read committed' (default), 'repeatable read', 'serializable'
    accessMode: 'read write',
    deferrable: false,
  },
);
```

> **Isolation level 선택 기준**은 [../database.md#6-transaction-isolation-levels](../database.md#6-transaction-isolation-levels)에 정식 정의가 있다. 기본은 `read committed`이고, 잔액·재고 차감은 조건부 `UPDATE`로 충분하다. 여러 행을 읽고 판단하는 규칙에만 `serializable`을 쓴다.

`repeatable read`와 `serializable`은 동시에 실행된 트랜잭션 중 하나를 SQLSTATE `40001`로 실패시키는 방식으로 동작한다. 정상 상황에서도 나는 오류이므로 **트랜잭션 전체를 처음부터 다시 실행**하는 재시도가 함께 있어야 한다:

```typescript
// src/core/database/serializable.ts
import { setTimeout as sleep } from 'node:timers/promises';
import { pgErrorCode } from './errors'; // ../drizzle-orm.md 「DB 오류 코드 읽기」

export async function withSerializableRetry<T>(run: () => Promise<T>, maxAttempts = 5): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await run();
    } catch (error) {
      const retryable = ['40001', '40P01'].includes(pgErrorCode(error) ?? ''); // 직렬화 실패, deadlock
      if (!retryable || attempt >= maxAttempts) throw error;
      await sleep(Math.random() * 50 * 2 ** attempt);
    }
  }
}

// 재시도는 트랜잭션 바깥에서 감싼다. 안에서 잡으면 이미 중단된 트랜잭션이라 다시 실패한다
await withSerializableRetry(() =>
  this.db.transaction(async (tx) => { /* ... */ }, { isolationLevel: 'serializable' }),
);
```

`run`은 여러 번 실행될 수 있으므로 메일 발송이나 외부 API 호출을 넣지 않는다.

## Transaction Propagation via CLS

**문제**: service A가 transaction을 시작하고, 내부에서 service B의 메서드를 호출하면, service B는 **자신의 `this.db`를 쓰므로 같은 트랜잭션에 참여하지 않는다**. 위처럼 `tx`를 인자로 넘기면 해결되지만, 한 트랜잭션에 여러 service와 repository가 깊게 이어지면 모든 메서드에 `tx`가 붙는다.

**그럴 때의 해결**: `nestjs-cls` + `@nestjs-cls/transactional` 플러그인으로 AsyncLocalStorage 기반 전파.

### 설치

```bash
npm i nestjs-cls @nestjs-cls/transactional @nestjs-cls/transactional-adapter-drizzle-orm
```

### Module 설정

```typescript
// src/app.module.ts
import { Module } from '@nestjs/common';
import { ClsModule } from 'nestjs-cls';
import { ClsPluginTransactional } from '@nestjs-cls/transactional';
import { TransactionalAdapterDrizzleOrm } from '@nestjs-cls/transactional-adapter-drizzle-orm';
import { DatabaseModule } from './core/database/database.module';
import { DATABASE_CONNECTION } from './core/database/database.tokens';

@Module({
  imports: [
    ClsModule.forRoot({
      global: true,
      middleware: { mount: true },
      plugins: [
        new ClsPluginTransactional({
          imports: [DatabaseModule],
          adapter: new TransactionalAdapterDrizzleOrm({
            drizzleInstanceToken: DATABASE_CONNECTION,
          }),
        }),
      ],
    }),
  ],
})
export class AppModule {}
```

### 사용

Repository는 `DATABASE_CONNECTION` 대신 `TransactionHost`를 주입받고 **모든 쿼리를 `txHost.tx`로** 실행한다. `txHost.tx`는 트랜잭션 안에서는 현재 tx, 밖에서는 일반 연결이다.

```typescript
// src/core/database/database.types.ts에 추가
import type { TransactionalAdapterDrizzleOrm } from '@nestjs-cls/transactional-adapter-drizzle-orm';
export type DatabaseTxAdapter = TransactionalAdapterDrizzleOrm<Database>;
```

```typescript
// src/modules/orders/orders.repository.ts
import { Injectable } from '@nestjs/common';
import { TransactionHost } from '@nestjs-cls/transactional';
import type { DatabaseTxAdapter } from '../../core/database/database.types';
import { orders } from '../../core/database/schema';

export type Order = typeof orders.$inferSelect;
export type NewOrder = typeof orders.$inferInsert;

@Injectable()
export class OrdersRepository {
  constructor(private readonly txHost: TransactionHost<DatabaseTxAdapter>) {}

  async create(data: NewOrder): Promise<Order> {
    const [created] = await this.txHost.tx.insert(orders).values(data).returning();
    return created!;
  }
}
```

```typescript
import { Transactional } from '@nestjs-cls/transactional';

@Injectable()
export class OrdersService {
  constructor(
    private readonly ordersRepo: OrdersRepository,
    private readonly usersService: UsersService,
    private readonly outboxRepo: OutboxRepository, // 안에서 쓰는 repository가 모두 TransactionHost를 쓴다
  ) {}

  @Transactional()
  async createOrder(userId: string, amount: number): Promise<Order> {
    const order = await this.ordersRepo.create({ userId, amount, status: 'draft' });
    await this.usersService.addSpent(userId, amount); // tx 인자가 없어진다
    // 알림은 여기서 보내지 않고 outboxEvents에 insert만 한다. 발행은 commit 뒤 relay가 한다
    await this.outboxRepo.add({
      aggregateType: 'Order',
      aggregateId: order.id,
      eventType: 'order.created',
      payload: { orderId: order.id, userId, amount },
    });
    return order;
  }
}
```

> **주의**: `DATABASE_CONNECTION`을 그대로 주입받은 repository는 `@Transactional()` 안에서 불려도 **트랜잭션에 참여하지 않는다.** 오류 없이 별도 연결로 commit되어, 중간에 실패하면 그 쓰기만 남는다. 앞의 `UsersRepository`도 함께 바꾸고, 실패시켰을 때 모두 rollback되는지 integration 테스트로 확인한다.

- outbox 테이블과 relay는 [../message-queues.md](../message-queues.md#outbox-pattern-transactional-outbox)에 있다.
- isolation level은 `@Transactional<DatabaseTxAdapter>({ isolationLevel: 'serializable' })`로 지정한다. 재시도는 이 메서드를 **호출하는 쪽**에서 `withSerializableRetry`로 감싼다.

### 두 방식 중 고르기

| | 명시적 `tx` 전달 (기본) | CLS 전파 |
|---|---|---|
| 트랜잭션 참여 여부 | 호출하는 코드에 보인다 | 보이지 않는다. repository 구현을 봐야 안다 |
| 빠뜨렸을 때 | 필수 `Tx` 인자면 컴파일 오류 | 조용히 별도 연결로 commit |
| 맞는 경우 | 한 트랜잭션에 service 두세 개 | 여러 단계로 깊게 이어지고 모든 repository를 함께 바꿀 수 있다 |

한 프로젝트에서 두 방식을 섞지 않는다.

## Connection Pool 설정

> **Pool tuning 원칙**(max connections, idle timeout, PgBouncer와의 관계)은 [../database.md#5-connection-pooling](../database.md#5-connection-pooling)에 정식 정의가 있다.

프로덕션 권장 설정:

```typescript
new Pool({
  connectionString: config.getOrThrow('DATABASE_URL'),
  // 인스턴스 수 × max가 PostgreSQL max_connections에서 관리용 여유를 뺀 값보다 작아야 한다
  // (배포 중에는 옛 인스턴스와 새 인스턴스가 함께 떠 있는 것까지 센다)
  max: 10,
  // Idle connection이 30초 동안 사용 안 되면 pool에서 제거
  idleTimeoutMillis: 30_000,
  // Pool에서 connection 획득 대기 시간 (초과 시 에러)
  connectionTimeoutMillis: 5_000,
  // true면 idle connection만 남았을 때 프로세스가 끝난다. 서버는 false(기본값), 일회성 스크립트는 true
  allowExitOnIdle: false,
  statement_timeout: 10_000, // 서버가 10초 넘는 쿼리를 취소한다
  query_timeout: 11_000, // 서버 응답이 아예 없을 때 클라이언트가 포기하는 시간. 위보다 길게
});
```

> Railway/Vercel/Supabase에서는 **PgBouncer** 뒤에 두고 connection pool을 transaction-mode로 설정하는 것이 일반적이다. transaction-mode에서는 이름 붙은 prepared statement가 실패할 수 있다. 이 문서의 `pg` 드라이버는 이름 없는 statement를 쓰므로 Drizzle의 `.prepare('name')`만 피하면 된다. `postgres`(postgres.js) 드라이버는 자동으로 prepare하므로 `postgres(url, { prepare: false })`로 끈다.

## Migration Workflow (drizzle-kit)

> **Migration 전략, backward compatibility, zero-downtime 원칙**은 [../drizzle-orm.md#4-migration-workflow](../drizzle-orm.md#4-migration-workflow)와 [../database.md#4-migration-strategy-drizzle-kit](../database.md#4-migration-strategy-drizzle-kit)에 정식 정의가 있다.

```typescript
// drizzle.config.ts
import { defineConfig } from 'drizzle-kit';

export default defineConfig({
  schema: './src/core/database/schema/index.ts',
  out: './drizzle',
  dialect: 'postgresql',
  dbCredentials: {
    url: process.env.DATABASE_URL!,
  },
  strict: true,
  verbose: true,
});
```

`package.json` 스크립트:

```json
{
  "scripts": {
    "db:generate": "drizzle-kit generate",
    "db:migrate": "drizzle-kit migrate",
    "db:push": "drizzle-kit push",
    "db:studio": "drizzle-kit studio"
  }
}
```

### Migration 실행 (CI/CD)

`db:migrate`는 **배포 파이프라인**에서 앱 시작 전에 실행한다. NestJS 앱 안에서 실행하지 마라. 이유:

- 여러 replica가 동시에 migration을 실행하면 race condition
- Migration 실패 시 앱이 restart loop에 빠짐
- Rollback이 어려워짐

```yaml
# 예: Railway — railway.toml
[deploy]
preDeployCommand = ["npm run db:migrate"]  # 배포마다 한 번. 실패하면 새 버전이 뜨지 않는다
startCommand = "node dist/main.js"         # 여기에 migration을 붙이면 replica마다, 재시작마다 실행된다
```

## `drizzle-zod`로 DTO/Schema 공유

Drizzle schema에서 Zod schema를 자동 생성해 DTO 중복을 줄인다.

```bash
npm i drizzle-zod zod
```

```typescript
// src/modules/users/dto/user.schema.ts
import { createInsertSchema, createSelectSchema } from 'drizzle-zod';
import { z } from 'zod';
import { users } from '../../../core/database/schema';

// 받을 필드를 고른다(pick). omit으로 빼면 나중에 추가된 role 같은 컬럼을 클라이언트가 채울 수 있다
export const createUserSchema = createInsertSchema(users, {
  email: z.email(),
  name: z.string().min(2).max(50),
  password: z.string().min(8), // 평문 입력. 저장 전에 해시한다
}).pick({ email: true, name: true, password: true });

// 응답도 같은 이유로 pick. omit이면 새로 추가된 민감 컬럼이 그대로 나간다
export const userResponseSchema = createSelectSchema(users).pick({
  id: true,
  email: true,
  name: true,
});

export type CreateUserInput = z.infer<typeof createUserSchema>;
export type UserPublic = z.infer<typeof userResponseSchema>;
```

Zod schema는 내장 pipe로 검증한다(NestJS 11에는 없다):

```typescript
// main.ts: app.useGlobalPipes(new StandardSchemaValidationPipe()); — '@nestjs/common'에서 import
@Post()
create(@Body({ schema: createUserSchema }) dto: CreateUserInput) { /* ... */ }
```

> **주의**: `ValidationPipe`는 class-validator 전용이라 Zod schema를 검증하지 않는다. 커뮤니티 라이브러리 `nestjs-zod`는 NestJS 새 메이저 지원이 늦으므로 `peerDependencies`가 지금 쓰는 NestJS를 포함할 때만 쓴다. 프로젝트 일관성상 **class-validator를 기본으로 하고 Drizzle schema는 DB 타입 생성에만 쓰는 것이 단순**하다.

## 안티패턴

### 1. Service에 `pg.Pool` 직접 주입

```typescript
// ❌ raw pool을 서비스가 직접 다룸
@Injectable()
export class UsersService {
  constructor(@Inject(DATABASE_POOL) private readonly pool: Pool) {}
  async findById(id: string) {
    const result = await this.pool.query('SELECT * FROM users WHERE id = $1', [id]);
    return result.rows[0];
  }
}
```

Drizzle의 type safety를 잃는다. `DATABASE_CONNECTION`(Drizzle 인스턴스)을 주입하고, raw SQL이 필요하면 `sql` template literal을 써라.

### 2. 매 요청마다 새 Drizzle 인스턴스 생성

```typescript
// ❌ 요청마다 drizzle() 호출 — 성능 최악
@Injectable()
export class BadService {
  getDb() {
    return drizzle(this.pool);
  }
}
```

`drizzle()` factory는 bootstrap 시 한 번만 호출하고 singleton으로 재사용하라.

### 3. Transaction 안에서 HTTP 호출

```typescript
// ❌ 외부 API 호출이 transaction lock을 잡고 있음 → DB connection 소진
await this.db.transaction(async (tx) => {
  await tx.insert(orders).values(data);
  await fetch('https://payment.example.com/charge', { /* ... */ }); // DB lock 유지
});
```

외부 API 호출은 transaction 밖에서 하고, 실패 시 compensating transaction으로 복구한다. 메시지 발행은 같은 transaction에서 outbox에 insert한다. 자세한 내용은 [../distributed-systems.md#idempotency-설계](../distributed-systems.md#idempotency-설계) 참조.

### 4. Migration을 앱 부트스트랩에서 실행

```typescript
// ❌ main.ts에서 migration 실행
await migrate(db, { migrationsFolder: './drizzle' });
```

여러 replica 동시 실행, rollback 불가 등 문제 발생. 배포 파이프라인의 release phase에서 한 번만 실행하라.

### 5. Pool 종료 hook 누락

```typescript
// ❌ 프로세스 종료 시 open connection이 남음
@Module({ providers: [ /* pool provider */ ] })
export class DatabaseModule {}  // PoolLifecycleService 없음
```

SIGTERM 시 pool.end()가 호출되지 않으면 connection leak이 발생한다. `PoolLifecycleService`를 반드시 구현하라.

### 6. `schema`를 `drizzle()` 호출에 전달하지 않음

```typescript
// ❌ db.query.users가 동작하지 않음
drizzle(pool) // schema 인자 누락
```

```typescript
// ✅
drizzle(pool, { schema })
```

`schema`를 전달해야 Drizzle의 relational query API(`db.query.table.findMany()` 등)가 활성화된다.

## Related

- [../drizzle-orm.md](../drizzle-orm.md) — Drizzle schema 정의, relation, 쿼리 빌더 기본
- [../database.md](../database.md) — Connection pooling, transaction isolation, migration 전략
- [./providers-di.md](./providers-di.md) — `useFactory`, Symbol 토큰, `@Global()`
- [./architecture.md](./architecture.md) — Core module 배치
- [./lifecycle-shutdown.md](./lifecycle-shutdown.md) — `enableShutdownHooks()` + pool.end()
- [./testing.md](./testing.md#integration-테스트-실제-db) — DB 테스트, 테스트 DB 보호 장치
- [./observability.md](./observability.md#custom-health-indicator) — Drizzle health indicator
- [../distributed-systems.md#idempotency-설계](../distributed-systems.md#idempotency-설계) — 트랜잭션과 외부 API 호출 분리

## References (공식 문서)

- [NestJS Docs — Custom Providers](https://docs.nestjs.com/fundamentals/custom-providers) — `useFactory`, `inject`, Symbol 토큰 (Drizzle integration의 기반)
- [Drizzle ORM — Getting Started with PostgreSQL](https://orm.drizzle.team/docs/get-started-postgresql) — `drizzle()` factory, `node-postgres` driver
- [Drizzle ORM — Transactions](https://orm.drizzle.team/docs/transactions) — `db.transaction()`, isolation level, nested transaction (savepoint)
- [Drizzle ORM — drizzle-kit CLI](https://orm.drizzle.team/docs/kit-overview) — `generate`, `migrate`, `push`, `studio` 명령
- [nestjs-cls — Drizzle ORM adapter](https://papooch.github.io/nestjs-cls/plugins/available-plugins/transactional/drizzle-orm-adapter) — `TransactionHost`, `@Transactional()`, isolation level 옵션
- [node-postgres — Pool](https://node-postgres.com/apis/pool) — Pool 옵션 (min/max/idleTimeoutMillis 등)
- [drizzle-zod](https://orm.drizzle.team/docs/zod) — `createInsertSchema`, `createSelectSchema`
