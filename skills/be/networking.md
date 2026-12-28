# Networking

## 목차

1. [HTTP/2 & HTTP/3](#http2--http3)
2. [gRPC vs REST](#grpc-vs-rest)
3. [WebSocket & SSE](#websocket--sse)
4. [TCP/IP 기본 & DNS](#tcpip-기본--dns)
5. [TLS/SSL Handshake](#tlsssl-handshake)
6. [Keep-Alive & Connection Pooling](#keep-alive--connection-pooling)
7. [실무 가이드라인](#실무-가이드라인)

## HTTP/2 & HTTP/3

### HTTP/2

* **Multiplexing**: 단일 TCP 연결에서 여러 요청/응답을 동시 전송 (HTTP 레벨의 Head-of-line blocking 해결. TCP 패킷이 유실되면 모든 스트림이 함께 멈추는 문제는 남는다)
* **Header compression** (HPACK): 반복 헤더를 효율적으로 압축
* **Server push**: 서버가 클라이언트 요청 없이 리소스 전송 (실무에서는 거의 안 씀)
* **Binary framing**: 텍스트 대신 바이너리 프레임으로 파싱 효율 향상
* **Stream priority**: 리소스 우선순위 지정. RFC 7540 방식은 [RFC 9113](https://www.rfc-editor.org/rfc/rfc9113.html#section-5.3)에서 deprecated됐으므로 기대지 않는다

```typescript
// Node.js HTTP/2 서버
import http2 from 'node:http2';
import fs from 'node:fs';

const server = http2.createSecureServer({
  key: fs.readFileSync('server.key'),
  cert: fs.readFileSync('server.crt'),
});

server.on('stream', (stream, headers) => {
  stream.on('error', (err) => logger.warn({ err }, 'HTTP/2 stream error')); // 없으면 스트림 오류로 프로세스가 죽는다
  stream.respond({ ':status': 200, 'content-type': 'application/json' });
  stream.end(JSON.stringify({ message: 'Hello HTTP/2' }));
});

server.listen(443);
```

### HTTP/3 (QUIC)

* UDP 기반 (TCP 대신) → 연결 수립 빠름 (첫 연결 1-RTT, 이전에 접속한 서버에 다시 연결할 때만 0-RTT 가능)
* **TCP Head-of-line blocking 완전 해결**: 스트림 간 독립적
* **연결 마이그레이션**: IP 변경 시에도 연결 유지 (모바일에 유리)
* TLS 1.3 내장 (별도 TLS handshake 불필요)

> 실무: Cloudflare, CDN이 알아서 HTTP/3 지원. 백엔드 서버는 HTTP/2까지만 직접 구현하는 경우가 대부분.

## gRPC vs REST

| 항목      | REST               | gRPC                    |
| ------- | ------------------ | ----------------------- |
| 프로토콜    | HTTP/1.1 or HTTP/2 | HTTP/2                  |
| 포맷      | JSON (텍스트)         | Protocol Buffers (바이너리) |
| 성능      | 보통                 | 빠름 (직렬화/역직렬화 효율)        |
| 스트리밍    | SSE, WebSocket     | 양방향 스트리밍 네이티브           |
| 브라우저 지원 | 네이티브             | grpc-web 필요          |
| 코드 생성   | OpenAPI (선택)       | .proto에서 자동 생성 (필수)     |
| 사용 사례   | 공개 API, 프론트엔드      | 마이크로서비스 간 통신            |

```protobuf
// user.proto
syntax = "proto3";

service UserService {
  rpc GetUser (GetUserRequest) returns (User);
  rpc ListUsers (ListUsersRequest) returns (stream User); // server streaming
}

message GetUserRequest {
  string id = 1;
}

message ListUsersRequest {}

message User {
  string id = 1;
  string name = 2;
  string email = 3;
}
```

```typescript
// gRPC 서버 (Node.js with @grpc/grpc-js)
import { once } from 'node:events';
import * as grpc from '@grpc/grpc-js';
import * as protoLoader from '@grpc/proto-loader';

interface User { id: string; name: string; email: string } // 실무에서는 proto-loader-gen-types로 생성

const packageDef = protoLoader.loadSync('user.proto');
const proto = grpc.loadPackageDefinition(packageDef) as unknown as {
  UserService: grpc.ServiceClientConstructor;
};

// gRPC는 async 핸들러의 reject를 처리하지 않는다. try/catch가 없으면 DB 오류 하나로 프로세스가 죽는다.
const getUser: grpc.handleUnaryCall<{ id: string }, User> = async (call, callback) => {
  try {
    const [user] = await db
      .select({ id: users.id, name: users.name, email: users.email })
      .from(users)
      .where(eq(users.id, call.request.id));
    if (user) callback(null, user);
    else callback({ code: grpc.status.NOT_FOUND, details: 'User not found' });
  } catch (err) {
    logger.error({ err }, 'getUser failed');
    callback({ code: grpc.status.INTERNAL, details: 'Internal error' }); // 내부 메시지는 노출하지 않는다
  }
};

const listUsers: grpc.handleServerStreamingCall<object, User> = async (call) => {
  try {
    // 전체를 메모리에 올리지 않고 postgres.js cursor로 나눠 읽는다
    const cursor = sql<User[]>`SELECT id, name, email FROM users ORDER BY id`.cursor(500);
    for await (const rows of cursor) {
      for (const user of rows) {
        if (call.cancelled) return;
        // write()가 false면 클라이언트가 느린 것이므로 비워질 때까지 기다린다 (backpressure)
        if (!call.write(user)) await once(call, 'drain', { signal: AbortSignal.timeout(30_000) });
      }
    }
    call.end();
  } catch (err) {
    logger.error({ err }, 'listUsers failed');
    call.emit('error', { code: grpc.status.INTERNAL, details: 'Internal error' });
  }
};

const server = new grpc.Server();
server.addService(proto.UserService.service, { getUser, listUsers });

// createInsecure()는 평문이다. 서비스 메시가 mTLS를 맡는 내부망이 아니면 createSsl()을 쓴다
server.bindAsync('0.0.0.0:50051', grpc.ServerCredentials.createInsecure(), (err, port) => {
  if (err) throw err;
  console.log(`gRPC server on :${port}`);
});
```

## WebSocket & SSE

### WebSocket

양방향 실시간 통신. 채팅, 실시간 게임, 협업 도구에 적합.

* **`error` 핸들러와 try/catch는 필수**다. 없으면 잘못된 JSON이나 잘못된 프레임 한 건으로 프로세스 전체가 죽는다.
* **토큰을 URL에 넣지 않는다.** 접근 로그와 프록시 로그에 남는다. 브라우저는 `HttpOnly` 쿠키를 쓰고, 쿠키를 쓰면 다른 사이트가 연결하지 못하도록 `Origin`을 검사한다.
* 인증은 연결을 수락하기 전(`upgrade`)에 끝낸다.

```typescript
import { createServer } from 'node:http';
import { WebSocketServer, WebSocket } from 'ws';
import { z } from 'zod';

const ALLOWED_ORIGINS = new Set(['https://app.example.com']);
const MessageSchema = z.object({ type: z.string().max(50), payload: z.unknown() });

const server = createServer();
// maxPayload 기본값은 100MiB라서 줄여 둔다
const wss = new WebSocketServer({ noServer: true, maxPayload: 64 * 1024 });
const clients = new Map<string, WebSocket>();
const alive = new WeakSet<WebSocket>();

server.on('upgrade', async (req, socket, head) => {
  const onSocketError = (err: Error) => logger.warn({ err }, 'Upgrade socket error');
  const reject = (status: string) => socket.end(`HTTP/1.1 ${status}\r\nConnection: close\r\n\r\n`);
  socket.on('error', onSocketError);

  try {
    if (!ALLOWED_ORIGINS.has(req.headers.origin ?? '')) return reject('403 Forbidden');
    const userId = await authenticateFromCookie(req); // 세션·토큰 검증, 실패하면 null
    if (!userId) return reject('401 Unauthorized');

    socket.off('error', onSocketError);
    wss.handleUpgrade(req, socket, head, (ws) => onConnection(ws, userId));
  } catch (err) {
    logger.error({ err }, 'WebSocket upgrade failed');
    reject('500 Internal Server Error');
  }
});

function onConnection(ws: WebSocket, userId: string) {
  // 사용자당 연결 하나. 여러 탭을 허용하려면 Map<string, Set<WebSocket>>을 쓴다
  clients.get(userId)?.close(4001, 'Replaced by a new connection');
  clients.set(userId, ws);

  ws.on('error', (err) => logger.warn({ err, userId }, 'WebSocket error'));

  ws.on('message', async (data) => {
    try {
      const message = MessageSchema.parse(JSON.parse(data.toString()));
      await handleMessage(userId, message);
    } catch (err) {
      logger.warn({ err, userId }, 'Invalid message or handler failure');
      ws.send(JSON.stringify({ type: 'error', payload: 'Invalid message' }));
    }
  });

  ws.on('close', () => {
    // 재접속했으면 Map에는 새 소켓이 있다. 옛 소켓의 close가 새 소켓을 지우지 않게 비교한다
    if (clients.get(userId) === ws) clients.delete(userId);
  });

  // Heartbeat (stale 연결 감지)
  alive.add(ws);
  ws.on('pong', () => alive.add(ws));
}

// Dead connection 정리
const heartbeat = setInterval(() => {
  for (const ws of wss.clients) {
    if (!alive.delete(ws)) {
      ws.terminate();
      continue;
    }
    ws.ping();
  }
}, 30000);
server.on('close', () => clearInterval(heartbeat));

server.listen(8080, '0.0.0.0');

// 특정 사용자에게 메시지 전송
function sendToUser(userId: string, data: unknown) {
  const ws = clients.get(userId);
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(data));
  }
}
```

### SSE (Server-Sent Events)

서버 → 클라이언트 단방향 스트림. 알림, 피드 업데이트에 적합.

```typescript
// Fastify SSE
app.get('/api/events', { preHandler: [app.authenticate] }, async (request, reply) => {
  const sub = redis.duplicate();
  let heartbeat: NodeJS.Timeout | undefined;
  sub.on('error', (err) => request.log.error({ err }, 'SSE redis error'));

  // 연결 종료 시 정리. 첫 await보다 먼저 등록해야 구독 중에 끊긴 연결도 정리된다
  reply.raw.on('close', () => {
    clearInterval(heartbeat);
    sub.disconnect();
  });

  // 헤더를 보내기 전에 구독한다. 여기서 실패하면 일반 에러 응답(5xx)이 나간다
  await sub.subscribe(`user:${request.user.sub}:events`);

  reply.hijack(); // 이후 응답은 Fastify가 아니라 이 핸들러가 직접 쓴다
  if (reply.raw.destroyed) return;
  reply.raw.writeHead(200, {
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache',
    'X-Accel-Buffering': 'no', // Nginx buffering 비활성화
  });

  // Redis Pub/Sub으로 이벤트 수신
  sub.on('message', (_channel, message) => {
    try {
      const event = JSON.parse(message) as { type: string; data: unknown };
      reply.raw.write(`event: ${event.type}\ndata: ${JSON.stringify(event.data)}\n\n`);
    } catch (err) {
      request.log.warn({ err }, 'Invalid event payload');
    }
  });

  // Heartbeat
  heartbeat = setInterval(() => reply.raw.write(': heartbeat\n\n'), 15000);
});
```

> * 연결마다 Redis 연결을 하나씩 쓰는 단순한 형태다. 동시 접속이 많으면 인스턴스당 구독 연결 하나를 두고 메모리에서 나눠 보낸다.
> * `reply.raw`로 쓰면 CORS 플러그인 등이 `reply`에 설정한 헤더가 나가지 않는다. 필요하면 `reply.getHeaders()`를 `writeHead`에 합친다.
> * Pub/Sub은 끊긴 동안의 이벤트를 보관하지 않는다. 유실되면 안 되면 Redis Streams와 `Last-Event-ID`로 이어 보낸다.

### WebSocket vs SSE

| 항목        | WebSocket   | SSE             |
| --------- | ----------- | --------------- |
| 방향        | 양방향         | 서버→클라이언트        |
| 프로토콜      | ws:// (별도) | HTTP            |
| 자동 재연결    | 수동 구현       | 브라우저 내장         |
| 바이너리      | 지원           | 텍스트만        |
| 프록시/LB 호환 | 설정 필요    | HTTP이므로 자연스러움 |
| 사용 사례     | 채팅, 게임      | 알림, 피드, 대시보드    |

## TCP/IP 기본 & DNS

### TCP 3-way Handshake

```
Client          Server
  |--- SYN ------->|
  |<-- SYN-ACK ----|
  |--- ACK ------->|
  |  연결 수립 완료   |
```

### DNS Resolution

```
브라우저 캐시 → OS 캐시 → Router 캐시
  → ISP DNS → Root DNS → TLD DNS (.com)
  → Authoritative DNS → IP 반환
```

```typescript
// Node.js DNS (dns.lookup vs dns.resolve)
// dns.lookup(): OS resolver 사용 (/etc/hosts, nsswitch.conf 반영), thread pool 소비. fetch·http의 기본값
// dns.resolve(): c-ares로 DNS 서버에 직접 질의, thread pool 미사용. /etc/hosts를 보지 않는다
// 둘 다 결과를 캐시하지 않는다

// HTTP client에서 DNS 캐싱: undici 내장 interceptor
import { Agent, interceptors } from 'undici';

const dispatcher = new Agent({
  keepAliveTimeout: 30000,
  keepAliveMaxTimeout: 60000,
}).compose(interceptors.dns({ maxTTL: 10_000 })); // 길게 잡으면 IP가 바뀐 뒤에도 옛 주소로 간다
```

## TLS/SSL Handshake

### TLS 1.3 (최신)

```
Client                              Server
  |--- ClientHello (cipher suites) -->|
  |<-- ServerHello + Certificate -----|
  |<-- Finished ----------------------|
  |--- Finished --------------------->|
  |        1-RTT로 완료              |
```

TLS 1.3은 1-RTT로 handshake 완료 (TLS 1.2는 2-RTT). 0-RTT 재연결도 지원 (replay attack 주의).

## Keep-Alive & Connection Pooling

### HTTP Keep-Alive

```typescript
// Node.js fetch/undici는 기본적으로 keep-alive 사용
import { Agent, setGlobalDispatcher } from 'undici';

const agent = new Agent({
  keepAliveTimeout: 30000,
  keepAliveMaxTimeout: 60000,
  pipelining: 1,
  connections: 50,    // 호스트당 최대 연결 수
});
setGlobalDispatcher(agent);
```

### DB Connection Pooling

```typescript
// PostgreSQL connection pool (pg 또는 postgres.js)
import postgres from 'postgres';

const sql = postgres({
  host: 'localhost',
  port: 5432,
  database: 'mydb',
  max: 10,            // 인스턴스당 최대 연결 수
  idle_timeout: 20,   // 유휴 연결 제거 (초)
  connect_timeout: 10,
  max_lifetime: 60 * 30, // 연결 최대 수명 30분
});

// Drizzle + postgres.js
import { drizzle } from 'drizzle-orm/postgres-js';
const db = drizzle(sql);
```

> `max`는 한 인스턴스가 아니라 **총량**으로 정한다: 인스턴스 수 × `max` < `max_connections` − 관리용 여유. 롤링 배포 중에는 신·구 인스턴스가 함께 떠 있으므로 그 수까지 센다. 기준은 [database.md](database.md#5-connection-pooling) 참조.

## 실무 가이드라인

1. **REST**: 공개 API, 프론트엔드-백엔드 통신의 기본
2. **gRPC**: 마이크로서비스 간 내부 통신 (성능 중요 시)
3. **WebSocket**: 양방향 실시간 필요 시 (채팅, 게임)
4. **SSE**: 서버→클라이언트 단방향 스트림 (알림, 피드)
5. **Connection pooling**: 모든 외부 연결(DB, Redis, HTTP)에 적용
6. **DNS**: 기본은 `dns.lookup()`. DNS가 병목으로 측정되면 캐싱을 붙인다. `dns.resolve()`로 바꾸면 `/etc/hosts`를 보지 않아 결과가 달라질 수 있다
7. **TLS**: 프로덕션에서 TLS 1.3 사용, TLS 1.2 이전은 비활성화

---

## Related

- [performance.md](performance.md) — HTTP 부하 테스트(autocannon·k6)·프로파일링
- [security.md](security.md) — CORS·CSRF·Rate Limiting
- [api-design.md](api-design.md) — REST 리소스 설계·상태 코드·Problem Details
- [observability.md](observability.md) — OpenTelemetry trace·구조화 로깅
