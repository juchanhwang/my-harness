# Debugging

## 목차

1. [Production Debugging 방법론](#production-debugging-방법론)
2. [Log-Based Debugging](#log-based-debugging)
3. [Remote Debugging (Node.js --inspect)](#remote-debugging-nodejs---inspect)
4. [Memory Leak 추적](#memory-leak-추적)
5. [CPU Profiling (Flame Graphs)](#cpu-profiling-flame-graphs)
6. [Database Slow Query 진단](#database-slow-query-진단)
7. [Network 문제 진단](#network-문제-진단)
8. [실무 디버깅 원칙](#실무-디버깅-원칙)

## Production Debugging 방법론

### 체계적 접근 (OODA Loop)

1. **Observe**: 증상 확인 (에러 로그, 메트릭, 알림)
2. **Orient**: 가설 수립 (무엇이 변경되었나? 배포? 트래픽?)
3. **Decide**: 조사 방향 결정 (로그? 프로파일링? 재현?)
4. **Act**: 조사 실행, 결과에 따라 반복

### 첫 5분 체크리스트

```bash
# 1. 서비스 상태 확인
curl -s http://localhost:3000/health/live | jq   # 프로세스
curl -s http://localhost:3000/health/ready | jq  # DB·Redis 등 의존성

# 2. 최근 배포 확인
git log --oneline -5

# 3. 에러 로그 확인
tail -f /var/log/app/error.log | jq

# 4. 리소스 확인
top -bn1 | head -20
df -h
free -m

# 5. 연결 확인
netstat -tlnp | grep 3000
pg_isready -h localhost
redis-cli ping
```

## Log-Based Debugging

### 구조화 로그 활용

로그는 구조화된 JSON 형식으로 저장한다. 디버깅 과정에서 검색/필터링/집계가 가능해야 한다.

> **Pino logger 설정 및 child logger 패턴**은 [observability.md](observability.md#2-structured-logging-pino)에 정식 정의가 있다.
> 디버깅 시점의 로깅 인프라 전반(serializers, redact, requestId 주입)은 `observability.md`를 참조한다.

### 로그 검색 패턴

```bash
# 요청 ID로 전체 요청 흐름 추적 (Fastify 기본 로그 키는 reqId)
cat app.log | jq 'select(.reqId == "abc-123")'

# 특정 에러 타입 필터
cat app.log | jq 'select(.err.type == "PaymentError")'

# 시간 범위 + 에러만
cat app.log | jq 'select(.level >= 50 and .time >= 1709000000000)'

# 느린 요청 찾기
cat app.log | jq 'select(.responseTime > 1000)'
```

## Remote Debugging (Node.js --inspect)

```bash
# 프로덕션에서 일시적으로 디버거 활성화
kill -USR1 <PID>  # SIGUSR1로 --inspect 활성화 (127.0.0.1:9229에만 열린다)

# SSH 터널로 원격 디버깅
ssh -L 9229:127.0.0.1:9229 production-server

# Chrome DevTools에서 chrome://inspect 접속

# 끝나면 프로세스를 재시작한다. DevTools 창을 닫아도 inspector 포트는 계속 열려 있다
```

> **주의**: 프로덕션에서 디버거는 최소한으로, 성능 영향 있음. 재현 가능하면 staging에서 디버깅.
>
> inspector에는 인증이 없다. `--inspect=0.0.0.0`으로 열지 않고 SSH 터널로만 붙는다. breakpoint에 멈추면 그 인스턴스의 모든 요청이 멈추므로 먼저 트래픽에서 뺀다. 프로덕션에서 이 기능을 쓰지 않는다면 `node --disable-sigusr1`로 막는다.

## Memory Leak 추적

### Chrome DevTools

```bash
node --inspect server.js
# Chrome DevTools → Memory 탭 → Heap Snapshot

# 비교 방법:
# 1. 초기 상태 스냅샷 (Snapshot 1)
# 2. 의심 동작 반복
# 3. GC 강제 실행 (Collect garbage 버튼)
# 4. 두 번째 스냅샷 (Snapshot 2)
# 5. Comparison 뷰로 증가한 객체 확인
```

### Heapdump (프로덕션)

스냅샷은 동기 작업이라 뜨는 동안 이벤트 루프가 멈추고, 힙의 약 2배 메모리가 필요해 컨테이너가 OOM kill될 수 있다([문서](https://nodejs.org/api/v8.html#v8writeheapsnapshotfilenameoptions)). 그래서 다음을 지킨다.

* **트래픽에서 뺀 인스턴스**에서만 뜬다.
* 파일에는 토큰·개인정보가 평문으로 들어 있다. 비밀 정보로 다루고, 분석이 끝나면 지운다.
* 임계값을 넘으면 반복해서 뜨는 타이머를 두지 않는다. 값이 내려올 때까지 계속 멈추고 디스크를 채운다.

```bash
# 1. 시그널로 한 번 뜨기
node --heapsnapshot-signal=SIGUSR2 --diagnostic-dir=/var/dumps server.js
kill -USR2 <PID>

# 2. OOM 직전에 한 번만 자동으로 뜨기 (OOM을 막지는 않는다. 원인 분석용)
node --heapsnapshot-near-heap-limit=1 --diagnostic-dir=/var/dumps server.js
```

```typescript
// 3. API로 트리거: 관리자 인증 + 내부망에서만 닿는 포트. 서버를 멈추는 작업이므로 GET이 아니라 POST
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { writeHeapSnapshot } from 'node:v8';

// mkdtemp는 0700 권한이라 다른 계정이 읽지 못한다
const debugDir = await mkdtemp(join(tmpdir(), 'debug-'));

app.post(
  '/debug/heapdump',
  { preHandler: [app.authenticate, app.authorize('admin')] },
  async () => ({
    filename: writeHeapSnapshot(join(debugDir, `heap-${Date.now()}.heapsnapshot`)),
  }),
);
```

> Fastify의 `config: { adminOnly: true }`는 커스텀 값을 담는 자리일 뿐 접근을 막지 않는다. 반드시 `preHandler`(NestJS는 Guard)로 검사한다. `authenticate`·`authorize` 구현은 [fastify/security.md](fastify/security.md#decorator-기반-authenticateauthorize) 참조.

## CPU Profiling (Flame Graphs)

```bash
# Node.js 내장 (가장 쉬움, 추가 설치 없음)
node --cpu-prof --cpu-prof-dir=./profiles server.js
# 부하 → 프로세스 정상 종료 → .cpuprofile을 Chrome DevTools Performance 탭에서 연다

# perf (Linux, 상세). 앱을 아래 플래그로 실행해야 JS 함수 이름이 보인다
node --perf-basic-prof-only-functions --interpreted-frames-native-stack server.js
perf record -F 99 -p <PID> -g -- sleep 30
perf script | stackcollapse-perf.pl | flamegraph.pl > flame.svg
```

> HTML flame graph가 필요하면 `npx 0x server.js`를 쓴다. clinic(`npx clinic flame`)은 저장소가 [유지보수가 활발하지 않다](https://github.com/clinicjs/node-clinic#readme)고 밝히므로 새로 도입하지 않는다.

```typescript
// 프로그래밍 방식: 실행 중인 프로세스를 정해진 시간만 측정
import { mkdtemp, writeFile } from 'node:fs/promises';
import { Session } from 'node:inspector/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const debugDir = await mkdtemp(join(tmpdir(), 'debug-'));
let profiling = false;

app.post<{ Body: { durationMs: number } }>(
  '/debug/cpu-profile',
  {
    preHandler: [app.authenticate, app.authorize('admin')],
    schema: {
      body: {
        type: 'object',
        properties: {
          // 상한이 없으면 요청 하나로 프로파일러를 무한히 켜 둘 수 있다
          durationMs: { type: 'integer', minimum: 1000, maximum: 30000, default: 10000 },
        },
      },
    },
  },
  async (request, reply) => {
    if (profiling) return reply.code(409).send(); // 동시 실행 금지. 본문은 Problem Details로 채운다
    profiling = true;
    const session = new Session();
    session.connect();

    try {
      await session.post('Profiler.enable');
      await session.post('Profiler.start');
      await sleep(request.body.durationMs);
      const { profile } = await session.post('Profiler.stop');

      const filename = join(debugDir, `cpu-${Date.now()}.cpuprofile`);
      await writeFile(filename, JSON.stringify(profile));
      return { filename };
    } finally {
      session.disconnect();
      profiling = false;
    }
  },
);
```

## Database Slow Query 진단

```sql
-- 현재 실행 중인 느린 쿼리
SELECT
  pid,
  now() - pg_stat_activity.query_start AS duration,
  query,
  state
FROM pg_stat_activity
WHERE (now() - pg_stat_activity.query_start) > interval '5 seconds'
AND state != 'idle'
ORDER BY duration DESC;

-- Lock 대기 중인 쿼리
SELECT
  blocked.pid AS blocked_pid,
  blocked.query AS blocked_query,
  blocking.pid AS blocking_pid,
  blocking.state AS blocking_state, -- 'idle in transaction'이면 커밋을 빠뜨린 코드를 의심
  blocking.query AS blocking_query
FROM pg_stat_activity blocked
CROSS JOIN LATERAL unnest(pg_blocking_pids(blocked.pid)) AS b(pid)
JOIN pg_stat_activity blocking ON blocking.pid = b.pid;

-- 느린 쿼리 중단: 먼저 쿼리만 취소한다 (연결은 유지)
SELECT pg_cancel_backend(<pid>);

-- 취소되지 않거나 'idle in transaction'이면 연결을 끊는다 (트랜잭션은 롤백된다)
SELECT pg_terminate_backend(<pid>);
```

## Network 문제 진단

```bash
# DNS 확인
dig api.example.com
nslookup api.example.com

# HTTP 상세 (timing 포함)
curl -w "@curl-format.txt" -o /dev/null -s https://api.example.com/health/live

# curl-format.txt:
#   time_namelookup:  %{time_namelookup}s\n
#   time_connect:     %{time_connect}s\n
#   time_appconnect:  %{time_appconnect}s\n  (TLS)
#   time_starttransfer:%{time_starttransfer}s\n  (TTFB)
#   time_total:       %{time_total}s\n

# TCP 연결 확인
nc -zv api.example.com 443

# 패킷 캡처 (tcpdump)
tcpdump -i eth0 port 5432 -w pg-traffic.pcap
```

## 실무 디버깅 원칙

1. **로그 먼저**: 90%의 문제는 구조화된 로그로 해결
2. **변경사항 확인**: "무엇이 바뀌었나?" — 배포, 설정, 트래픽
3. **재현 가능하면 staging에서**: 프로덕션 디버깅은 최후 수단
4. **시간 제한**: 15분 이상 막히면 접근 방법 변경
5. **기록**: 디버깅 과정과 결과를 문서화 (포스트모템에 활용)
6. **도구 익혀두기**: 위기 상황에서 새 도구 배우기는 늦음

---

## Related

- [observability.md](observability.md) — Pino 구조화 로깅·OpenTelemetry trace
- [performance.md](performance.md) — N+1 탐지·메모리 누수 패턴·부하 테스트·인덱스 점검 SQL
- [error-handling.md](error-handling.md) — 에러 분류·AppError 계층
- [nodejs-internals.md](nodejs-internals.md) — V8 GC·메모리 구조
