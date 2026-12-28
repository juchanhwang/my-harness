# Node.js Internals

## 목차

1. [Event Loop 심층](#event-loop-심층)
2. [libuv & Thread Pool](#libuv--thread-pool)
3. [Worker Threads vs Cluster](#worker-threads-vs-cluster)
4. [Memory Management & V8 GC](#memory-management--v8-gc)
5. [Buffer & Stream 패턴](#buffer--stream-패턴)
6. [실무 가이드라인](#실무-가이드라인)

## Event Loop 심층

Node.js event loop는 libuv 위에서 동작하며, 6개 phase를 순환한다.

```
   ┌───────────────────────────┐
┌─>│         timers            │  setTimeout, setInterval
│  └─────────────┬─────────────┘
│  ┌─────────────▼─────────────┐
│  │     pending callbacks     │  이전 iteration에서 defer된 I/O 콜백
│  └─────────────┬─────────────┘
│  ┌─────────────▼─────────────┐
│  │       idle, prepare       │  내부용
│  └─────────────┬─────────────┘
│  ┌─────────────▼─────────────┐
│  │          poll              │  새 I/O 이벤트 조회, I/O 콜백 실행
│  └─────────────┬─────────────┘
│  ┌─────────────▼─────────────┐
│  │          check             │  setImmediate
│  └─────────────┬─────────────┘
│  ┌─────────────▼─────────────┐
│  │      close callbacks      │  socket.on('close', ...)
│  └─────────────┬─────────────┘
└─────────────────┘

콜백 하나가 끝날 때마다 (phase와 무관): microtask queue 실행
  1. process.nextTick() — 최우선
  2. Promise.then() — 그 다음
```

> Node.js 20(libuv 1.45)부터 timers는 loop에 들어가기 전에 한 번 실행되고, 이후 매 반복에서는 poll phase **뒤에** 실행된다([문서](https://nodejs.org/en/learn/asynchronous-work/event-loop-timers-and-nexttick)). 그림의 순서에 기대어 timer와 I/O 콜백의 선후를 가정하지 않는다.

### Phase 별 동작

```typescript
// timers phase
setTimeout(() => console.log('timer 1'), 0);
setTimeout(() => console.log('timer 2'), 0);

// check phase
setImmediate(() => console.log('immediate 1'));
setImmediate(() => console.log('immediate 2'));

// microtask (현재 작업이 끝나는 즉시 실행)
process.nextTick(() => console.log('nextTick'));
Promise.resolve().then(() => console.log('promise'));

// 보장되는 순서:
// - CommonJS: nextTick → promise → (timer / immediate)
// - ESM: promise → nextTick → (timer / immediate)
//   ESM 본문은 이미 microtask 안에서 실행되므로 남은 promise가 먼저 비워진다
// - timer 1 → timer 2, immediate 1 → immediate 2
// timer와 immediate 중 어느 쪽이 먼저인지는 메인 모듈에서 정해져 있지 않다 (아래 절)
```

### setTimeout vs setImmediate

```typescript
// 메인 모듈에서: 순서 비결정적 (timer의 threshold에 의존)
setTimeout(() => console.log('timeout'), 0);
setImmediate(() => console.log('immediate'));

// I/O 콜백 내에서: setImmediate가 항상 먼저
const fs = require('node:fs');
fs.readFile('/dev/null', () => {
  setTimeout(() => console.log('timeout'), 0);
  setImmediate(() => console.log('immediate'));
  // 항상: immediate → timeout
});
```

## libuv & Thread Pool

libuv는 비동기 I/O를 위한 C 라이브러리. 플랫폼별 I/O multiplexing을 추상화.

* **epoll** (Linux), **kqueue** (macOS), **IOCP** (Windows)
* 네트워크 I/O: OS 커널이 비동기 처리 (thread pool 사용 안 함)
* 파일 I/O, DNS lookup, crypto: thread pool 사용 (기본 4개 스레드)

```bash
# Thread pool 크기 조절 (최대 1024): 프로세스를 시작할 때 환경 변수로 준다.
# 코드 안에서 process.env.UV_THREADPOOL_SIZE를 바꾸면 pool이 이미 만들어진 뒤라 적용이 보장되지 않는다.
UV_THREADPOOL_SIZE=8 node server.js
```

```typescript
// Thread pool을 사용하는 작업들 (비동기 API):
// - fs.* (파일 시스템)
// - dns.lookup() (dns.resolve()는 c-ares로 비동기)
// - crypto.pbkdf2(), crypto.scrypt(), crypto.randomBytes()
// - zlib.*

// 이벤트 루프 지연과 thread pool 대기를 따로 잰다
import { stat } from 'node:fs/promises';
import { monitorEventLoopDelay } from 'node:perf_hooks';

const h = monitorEventLoopDelay({ resolution: 20 });
h.enable();

setInterval(async () => {
  const startedAt = performance.now();
  await stat('.'); // 원래 1ms 안에 끝나는 thread pool 작업
  console.log({
    // 높으면: 메인 스레드에서 도는 동기 코드가 원인
    loopP99: h.percentile(99) / 1e6, // ms
    loopMax: h.max / 1e6,
    // loop 지연은 낮은데 이 값만 높으면: thread pool이 밀렸다
    threadPoolMs: performance.now() - startedAt,
  });
  h.reset();
}, 5000);
```

## Worker Threads vs Cluster

### Worker Threads

CPU-intensive 작업을 별도 스레드에서 실행. 메모리 공유 가능 (SharedArrayBuffer).

```typescript
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';

if (isMainThread) {
  // 메인 스레드
  function runWorker(data: unknown): Promise<unknown> {
    return new Promise((resolve, reject) => {
      // CommonJS로 빌드하면 import.meta.url 대신 __filename
      const worker = new Worker(new URL(import.meta.url), { workerData: data });
      worker.once('message', resolve);
      worker.once('error', reject);
      // 응답 없이 code 0으로 끝나도 reject해야 요청이 영원히 대기하지 않는다 (응답한 뒤면 무시된다)
      worker.once('exit', (code) => {
        reject(new Error(`Worker exited with code ${code} before responding`));
      });
    });
  }

  // CPU-intensive 작업을 worker로 오프로드
  // 요청마다 스레드를 만들므로 동시 요청이 많으면 아래 Worker Thread Pool을 쓴다
  app.post('/api/reports/generate', async (request, reply) => {
    const result = await runWorker({
      type: 'generate-report',
      data: request.body,
    });
    return reply.send(result);
  });

} else {
  // Worker 스레드
  const { type, data } = workerData;

  switch (type) {
    case 'generate-report': {
      const report = heavyComputation(data);
      parentPort!.postMessage(report);
      break;
    }
  }
}
```

### Worker Thread Pool

실무에서는 죽은 워커 교체·대기열 상한·취소가 들어 있는 [piscina](https://github.com/piscinajs/piscina)를 쓴다.

```typescript
import { Piscina } from 'piscina';

const pool = new Piscina({
  // default export 함수가 작업을 처리하는 파일 (빌드 결과물 경로)
  filename: new URL('./report.worker.js', import.meta.url).href,
  maxThreads: 4,
  maxQueue: 100,        // 넘으면 즉시 reject → 503으로 응답
  idleTimeout: 30_000,
});

// 상한 시간을 넘기면 작업을 취소하고 워커를 교체한다
const report = await pool.run(data, { signal: AbortSignal.timeout(30_000) });

await pool.close(); // graceful shutdown에서 호출
```

직접 만든다면 워커가 죽었을 때를 반드시 처리한다. 처리하지 않으면 죽은 워커 자리만큼 작업이 영원히 대기한다.

```typescript
import { Worker } from 'node:worker_threads';

interface Job {
  task: unknown;
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
}

class WorkerPool {
  private readonly workers = new Set<Worker>();
  private readonly freeWorkers = new Set<Worker>();
  private readonly running = new Map<Worker, Job>();
  private readonly queue: Job[] = [];
  private closed = false;

  constructor(
    private readonly workerFile: string | URL,
    private readonly size = 4,
    private readonly maxQueue = 1000,
  ) {}

  execute(task: unknown): Promise<unknown> {
    if (this.closed) return Promise.reject(new Error('WorkerPool is closed'));
    if (this.queue.length >= this.maxQueue) return Promise.reject(new Error('WorkerPool queue is full'));
    return new Promise((resolve, reject) => {
      this.queue.push({ task, resolve, reject });
      this.dispatch();
    });
  }

  private dispatch(): void {
    while (!this.closed && this.queue.length > 0) {
      const worker = this.acquireWorker();
      if (!worker) return; // 모두 바쁨 → 작업이 끝나거나 워커가 죽으면 다시 호출된다
      const job = this.queue.shift()!;
      try {
        worker.postMessage(job.task);
        this.running.set(worker, job);
      } catch (err) {
        // 함수처럼 복사할 수 없는 값이면 DataCloneError
        this.freeWorkers.add(worker);
        job.reject(err as Error);
      }
    }
  }

  private acquireWorker(): Worker | undefined {
    const [free] = this.freeWorkers;
    if (free) {
      this.freeWorkers.delete(free);
      return free;
    }
    // 작업이 있을 때만 만든다. 죽은 워커의 자리도 여기서 다시 채워지고,
    // 워커 파일 자체가 깨져 있어도 무한 재시작에 빠지지 않는다.
    return this.workers.size < this.size ? this.createWorker() : undefined;
  }

  private createWorker(): Worker {
    const worker = new Worker(this.workerFile);
    this.workers.add(worker);

    worker.on('message', (result) => {
      const job = this.running.get(worker);
      this.running.delete(worker);
      this.freeWorkers.add(worker);
      job?.resolve(result);
      this.dispatch();
    });
    worker.on('error', (err) => this.failRunning(worker, err as Error));
    worker.on('exit', (code) => {
      this.workers.delete(worker);
      this.freeWorkers.delete(worker);
      this.failRunning(worker, new Error(`Worker exited with code ${code}`));
      this.dispatch(); // 대기 중인 작업이 있으면 새 워커를 만든다
    });
    return worker;
  }

  private failRunning(worker: Worker, err: Error): void {
    this.running.get(worker)?.reject(err);
    this.running.delete(worker);
  }

  async close(): Promise<void> {
    this.closed = true;
    for (const job of this.queue.splice(0)) job.reject(new Error('WorkerPool is closed'));
    await Promise.all([...this.workers].map((worker) => worker.terminate()));
  }
}
```

### Cluster

멀티 프로세스로 CPU 코어를 활용. 각 프로세스가 독립 메모리.

```typescript
import cluster from 'node:cluster';
import os from 'node:os';

if (cluster.isPrimary) {
  // os.cpus().length는 호스트의 코어 수라서 컨테이너 CPU 제한이 반영되지 않는다
  const workerCount = os.availableParallelism();
  console.log(`Primary ${process.pid}: forking ${workerCount} workers`);

  for (let i = 0; i < workerCount; i++) {
    cluster.fork();
  }

  cluster.on('exit', (worker, code, signal) => {
    console.log(`Worker ${worker.process.pid} died (${signal || code})`);
    if (!worker.exitedAfterDisconnect) cluster.fork(); // 비정상 종료만 재시작
  });

} else {
  // 각 worker가 동일한 서버 실행
  const app = buildFastifyApp();
  // Fastify 기본 host는 localhost라서, 지정하지 않으면 컨테이너 밖에서 접속할 수 없다
  await app.listen({ port: 3000, host: '0.0.0.0' });
  console.log(`Worker ${process.pid} started`);
}
```

> **실무**: 대부분의 경우 Cluster 대신 Docker/Kubernetes로 여러 인스턴스를 실행하는 것이 관리가 쉽다. Worker Threads는 CPU-intensive 작업(이미지 처리, PDF 생성 등)에만 사용.

## Memory Management & V8 GC

> **이 파일은 V8 메모리 구조·GC 알고리즘·메모리 튜닝 옵션의 SSOT**다. 실제 leak 진단 절차는 [debugging.md](debugging.md#memory-leak-추적)를, 흔한 leak 패턴은 [performance.md](performance.md#memory-leak-진단)를 참조한다.

### V8 메모리 구조

```
┌─────────────────────────────────────┐
│           V8 Heap                   │
│  ┌───────────┐  ┌────────────────┐  │
│  │ New Space  │  │   Old Space    │  │
│  │ (Young)    │  │   (Tenured)    │  │
│  │ (*)        │  │  (*)           │  │
│  │            │  │                │  │
│  │ Semi-space │  │ Mark-Sweep     │  │
│  │ Scavenge   │  │ Mark-Compact   │  │
│  └───────────┘  └────────────────┘  │
│  ┌───────────┐  ┌────────────────┐  │
│  │ Code Space│  │  Large Object  │  │
│  │           │  │  Space         │  │
│  └───────────┘  └────────────────┘  │
└─────────────────────────────────────┘
```

> (*) 고정값이 아니다. 기본 한도는 Node.js 버전과 머신·컨테이너의 메모리에 따라 정해진다(예: Node.js 24에서 RAM 16GB는 약 4.2GB, 메모리 제한 512MB 컨테이너는 약 260MB). 실제 값은 `v8.getHeapStatistics().heap_size_limit`로 확인한다. semi-space 크기도 이 한도를 따른다.

### GC 알고리즘

**Scavenge (Minor GC)** — New Space

* 빈번, 빠름 (1-2ms)
* Semi-space copying: 살아있는 객체를 다른 반쪽으로 복사
* 2번 Scavenge 생존 → Old Space로 승격 (promotion)

**Mark-Sweep (Major GC)** — Old Space

* 덜 빈번, 느림 (수십~수백 ms)
* Mark: 루트에서 도달 가능한 객체 표시
* Sweep: 표시되지 않은 객체의 메모리 해제

**Mark-Compact** — Old Space

* Mark-Sweep 후 메모리 단편화 해소
* 살아있는 객체를 한쪽으로 모아 연속 공간 확보

### 메모리 설정

```bash
# 최대 힙 크기 설정
node --max-old-space-size=4096 server.js  # 4GB

# 컨테이너: 메모리 제한에 대한 비율로 준다. Buffer·스레드 스택은 힙 밖이므로 여유를 남긴다
node --max-old-space-size-percentage=75 server.js

# GC 로그
node --trace-gc server.js
```

```typescript
// 프로그래밍 방식으로 메모리 확인
setInterval(() => {
  const mem = process.memoryUsage();
  console.log({
    rss: `${(mem.rss / 1024 / 1024).toFixed(1)}MB`,        // 전체 RSS
    heapTotal: `${(mem.heapTotal / 1024 / 1024).toFixed(1)}MB`,
    heapUsed: `${(mem.heapUsed / 1024 / 1024).toFixed(1)}MB`,
    external: `${(mem.external / 1024 / 1024).toFixed(1)}MB`, // C++ 객체
    arrayBuffers: `${(mem.arrayBuffers / 1024 / 1024).toFixed(1)}MB`,
  });
}, 10000);
```

## Buffer & Stream 패턴

### Stream으로 대용량 파일 처리

```typescript
import { createReadStream, createWriteStream } from 'node:fs';
import { pipeline } from 'node:stream/promises';
import { createGzip } from 'node:zlib';

// 행별 처리: 청크는 행 중간에서 잘리므로 마지막 조각을 다음 청크에 이어 붙인다
async function* toUpperLines(source: AsyncIterable<string>) {
  let rest = '';
  for await (const chunk of source) {
    const lines = (rest + chunk).split('\n');
    rest = lines.pop() ?? '';
    for (const line of lines) yield `${line.toUpperCase()}\n`;
  }
  if (rest) yield rest.toUpperCase();
}

// 파일을 읽고 → 변환하고 → 압축해서 → 쓰기
await pipeline(
  // encoding을 주면 청크 경계에 걸린 멀티바이트 문자(한글 등)를 합쳐서 넘긴다.
  // chunk.toString()을 직접 부르면 경계에서 글자가 깨진다.
  createReadStream('input.csv', { encoding: 'utf8' }),
  toUpperLines,
  createGzip(),
  createWriteStream('output.csv.gz'),
);
```

> 따옴표 안에 줄바꿈이 들어 있는 CSV는 `\n`으로 나누면 틀린다. 이런 파일은 `csv-parse` 같은 파서를 쓴다.

```typescript
// HTTP 응답에 스트리밍 (postgres.js cursor. Drizzle 0.45의 PostgreSQL 쿼리 빌더에는 cursor가 없다)
import { Readable } from 'node:stream';

// 엑셀이 =, +, -, @로 시작하는 문자열을 수식으로 실행하지 않도록 막고, 구분자·따옴표를 이스케이프한다
const csvCell = (value: unknown): string => {
  let text = String(value ?? '');
  if (/^[=+\-@\t\r]/.test(text) && Number.isNaN(Number(text))) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
};

app.get('/api/export', { preHandler: [app.authenticate] }, async (request, reply) => {
  const cursor = sql<{ id: string; amount: string; created_at: string }[]>`
    SELECT id, amount, created_at::text AS created_at
    FROM orders WHERE user_id = ${request.user.sub} ORDER BY id
  `.cursor(500); // 500행씩 가져온다

  async function* toCsv() {
    yield 'id,amount,created_at\n';
    for await (const rows of cursor) {
      yield rows
        .map((row) => `${[row.id, row.amount, row.created_at].map(csvCell).join(',')}\n`)
        .join('');
    }
  }

  // 스트림을 바로 넘긴다. 다 채운 뒤에 send하면 전체가 메모리에 쌓인다.
  return reply
    .header('Content-Type', 'text/csv; charset=utf-8')
    .header('Content-Disposition', 'attachment; filename="orders.csv"')
    .send(Readable.from(toCsv()));
});
```

> 내보내는 동안 DB 연결 하나를 계속 쓴다. 동시 내보내기 수를 제한하거나 전용 pool·read replica를 쓴다.

### Buffer 패턴

```typescript
// Buffer 생성 (보안: Buffer.alloc은 0으로 초기화)
const buf = Buffer.alloc(256);      // 안전
const unsafe = Buffer.allocUnsafe(256); // 빠르지만 이전 메모리 데이터 노출 가능

// Buffer 풀링 (빈번한 할당 최적화)
// Buffer.poolSize >>> 1 보다 작은 Buffer는 내부 pool에서 할당
// poolSize 기본값은 Node.js 24.18·26.3부터 64KiB, 그 전에는 8KiB
const small = Buffer.from('hello');                      // pool 사용 (from, allocUnsafe, concat)
const large = Buffer.allocUnsafe(Buffer.poolSize);       // 크기 초과 → 별도 할당
const zeroed = Buffer.alloc(16);                         // alloc은 크기와 상관없이 pool을 쓰지 않는다

// 인코딩 변환
const base64 = Buffer.from('Hello World').toString('base64');
const hex = Buffer.from('Hello World').toString('hex');
```

## 실무 가이드라인

1. **Event loop 블로킹 금지**: CPU-intensive 작업은 Worker Thread로
2. **`setImmediate` > `setTimeout(fn, 0)`**: I/O 콜백 후 즉시 실행이 필요하면 setImmediate
3. **`process.nextTick` 남용 금지**: I/O starvation 가능. Promise 사용 권장
4. **Stream 사용**: 대용량 데이터는 반드시 Stream으로. 메모리에 전체 로드 금지
5. **UV_THREADPOOL_SIZE**: thread pool 대기가 측정되면 크기 증가 고려 (프로세스 시작 전 환경 변수로 설정)
6. **메모리 모니터링**: 프로덕션에서 heapUsed 추이 모니터링, 우상향이면 leak 의심

---

## Related

- [performance.md](performance.md) — 메모리 누수 패턴·부하 테스트·쿼리 최적화
- [concurrency.md](concurrency.md) — Race condition·낙관적/비관적 락·Mutex·Semaphore
- [debugging.md](debugging.md) — Heap snapshot·V8 inspector
- [resilience.md](resilience.md) — 프로세스 종료·graceful shutdown
