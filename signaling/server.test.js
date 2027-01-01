// 실행: npm test
import assert from "node:assert/strict";
import { once } from "node:events";
import net from "node:net";
import { afterEach, beforeEach, test } from "node:test";
import { setTimeout } from "node:timers/promises";
import { SignJWT } from "jose";
import WebSocket from "ws";
import { createSignalingServer } from "./server.js";

const SECRET = "test-secret-" + "x".repeat(32);
const ROOM = "dorandoran-room";
let app;
let clients;

async function start(options = {}) {
  app = createSignalingServer({ secret: SECRET, log: () => {}, ...options });
  app.server.listen(0, "127.0.0.1");
  await once(app.server, "listening");
}

const url = (scheme = "ws") => `${scheme}://127.0.0.1:${app.server.address().port}/`;

function token(sub, { secret = SECRET, alg = "HS256", exp = "1h" } = {}) {
  const jwt = new SignJWT({}).setProtectedHeader({ alg });
  if (sub !== undefined) jwt.setSubject(sub);
  if (exp) jwt.setExpirationTime(exp);
  return jwt.sign(new TextEncoder().encode(secret));
}

async function connect(device, options) {
  const ws = new WebSocket(url(), { headers: { Authorization: `Bearer ${await token(device)}` }, ...options });
  clients.push(ws);
  const queue = [];
  const waiting = [];
  ws.on("message", (data) => {
    const msg = JSON.parse(data);
    waiting.length ? waiting.shift()(msg) : queue.push(msg);
  });
  ws.on("error", () => {});
  ws.next = (type) => {
    const received = queue.length ? Promise.resolve(queue.shift()) : new Promise((resolve) => waiting.push(resolve));
    return received.then((msg) => {
      assert.equal(msg.type, type);
      return msg;
    });
  };
  ws.json = (msg) => ws.send(JSON.stringify(msg));
  // 보낸 메시지가 모두 처리될 때까지 기다린 뒤 받은 것이 없는지 확인한다.
  ws.silent = async () => {
    ws.ping();
    await once(ws, "pong");
    assert.deepEqual(queue, []);
  };
  await once(ws, "open");
  return ws;
}

async function listen(device) {
  const ws = await connect(device);
  ws.json({ type: "subscribe", roomId: ROOM });
  await ws.next("subscribed");
  return ws;
}

/** 앱과 같은 순서로 전화를 건다. */
async function dial(callId = "call-1") {
  const callee = await listen("B");
  const callerListen = await listen("A");
  callerListen.json({ type: "call", roomId: ROOM, callId, callerNumber: "01011112222", calleeNumber: "01033334444" });
  const incoming = await callee.next("incoming");
  const caller = await connect("A");
  caller.json({ type: "join", roomId: ROOM, callId, role: "caller" });
  await caller.next("joined");
  return { callee, callerListen, caller, incoming };
}

async function refusedStatus(headers) {
  const ws = new WebSocket(url(), { headers });
  ws.on("error", () => {});
  const [, res] = await once(ws, "unexpected-response");
  res.resume();
  return res.statusCode;
}

beforeEach(() => {
  clients = [];
});
afterEach(async () => {
  clients.forEach((ws) => ws.terminate());
  await app?.close();
  app = undefined;
});

test("짧은 AUTH_SECRET이면 시작하지 않는다", () => {
  assert.throws(() => createSignalingServer({ secret: "short" }));
  assert.throws(() => createSignalingServer({}));
});

test("/health", async () => {
  await start();
  const res = await fetch(url("http") + "health");
  assert.equal(res.status, 200);
  assert.equal(await res.text(), "ok");
  assert.equal((await fetch(url("http"))).status, 404);
});

test("토큰이 없거나 잘못되면 401", async () => {
  await start();
  const none = Buffer.from('{"alg":"none"}').toString("base64url");
  const body = Buffer.from('{"sub":"A","exp":9999999999}').toString("base64url");
  const bad = [
    "",
    "garbage",
    `${none}.${body}.`,
    await token("A", { secret: "y".repeat(40) }),
    await token("A", { alg: "HS512", secret: "x".repeat(64) }),
    await token("A", { exp: "-1s" }),
    await token("A", { exp: null }),
    await token(undefined),
    await token(""),
  ];
  assert.equal(await refusedStatus({}), 401);
  for (const value of bad) assert.equal(await refusedStatus({ Authorization: `Bearer ${value}` }), 401);
  assert.equal(await refusedStatus({ Authorization: `Basic ${await token("A")}` }), 401);
  assert.equal(app.stats().connections, 0);
});

test("발신, 수락, offer/answer/ICE 교환, 종료", async () => {
  await start();
  const { callee, callerListen, caller, incoming } = await dial();
  assert.deepEqual(incoming, {
    type: "incoming",
    roomId: ROOM,
    callId: "call-1",
    callerNumber: "01011112222",
    calleeNumber: "01033334444",
  });

  // 받기 전에 보낸 offer와 ICE는 보관했다가 수락하면 전달한다.
  caller.json({ type: "offer", roomId: ROOM, callId: "call-1", offer: { type: "offer", sdp: "o" } });
  caller.json({ type: "ice", roomId: ROOM, callId: "call-1", candidate: { candidate: "c1" } });
  await caller.silent();
  await callee.silent();
  callee.json({ type: "accept", roomId: ROOM, callId: "call-1" });
  assert.equal((await caller.next("callee_joined")).callId, "call-1");
  assert.deepEqual((await callee.next("offer")).offer, { type: "offer", sdp: "o" });
  assert.deepEqual((await callee.next("ice")).candidate, { candidate: "c1" });

  callee.json({ type: "answer", callId: "call-1", answer: { type: "answer", sdp: "a" } });
  callee.json({ type: "ice", callId: "call-1", candidate: { candidate: "c2" } });
  assert.equal((await caller.next("answer")).answer.sdp, "a");
  assert.equal((await caller.next("ice")).candidate.candidate, "c2");
  caller.json({ type: "ice", callId: "call-1", candidate: { candidate: "c3" } });
  assert.equal((await callee.next("ice")).candidate.candidate, "c3");

  // 앱은 두 연결 모두로 hangup을 보낸다. 상대는 한 번만 받는다.
  callerListen.json({ type: "hangup", callId: "call-1" });
  caller.json({ type: "hangup", callId: "call-1" });
  assert.equal((await callee.next("hangup")).callId, "call-1");
  await caller.next("hangup");
  await callee.silent();
  assert.equal(app.stats().calls, 0);
});

test("거절하면 발신자에게 알린다", async () => {
  await start();
  const { callee, caller } = await dial();
  callee.json({ type: "reject", roomId: ROOM, callId: "call-1" });
  assert.equal((await caller.next("rejected")).callId, "call-1");
  assert.equal(app.stats().calls, 0);
});

test("받기 전에 발신자가 끊거나 연결이 끊기면 벨을 멈춘다", async () => {
  await start();
  const first = await dial();
  first.caller.json({ type: "hangup", callId: "call-1" });
  assert.equal((await first.callee.next("hangup")).callId, "call-1");

  first.callerListen.json({ type: "call", roomId: ROOM, callId: "call-2" });
  await first.callee.next("incoming");
  first.callerListen.terminate();
  assert.equal((await first.callee.next("hangup")).callId, "call-2");
});

test("통화에 참여하지 않은 기기는 끼어들 수 없다", async () => {
  await start();
  const { callee, caller } = await dial();
  const other = await listen("C");
  other.json({ type: "join", roomId: ROOM, callId: "call-1", role: "caller" });
  other.json({ type: "call", roomId: ROOM, callId: "call-1" });
  other.json({ type: "hangup", callId: "call-1" });
  other.json({ type: "offer", callId: "call-1", offer: { sdp: "evil" } });
  await other.silent();
  await callee.silent();

  callee.json({ type: "accept", callId: "call-1" });
  await caller.next("callee_joined");
  other.json({ type: "accept", callId: "call-1" });
  other.json({ type: "reject", callId: "call-1" });
  other.json({ type: "join", roomId: ROOM, callId: "call-1", role: "callee" });
  other.json({ type: "answer", callId: "call-1", answer: { sdp: "evil" } });
  other.json({ type: "ice", callId: "call-1", candidate: {} });
  await other.silent();
  await caller.silent();
  await callee.silent();
  assert.equal(app.stats().calls, 1);
});

test("join이 call보다 먼저 도착해도 발신 연결을 유지한다", async () => {
  await start();
  const callee = await listen("B");
  const caller = await connect("A");
  caller.json({ type: "join", roomId: ROOM, callId: "x", role: "caller" });
  await caller.next("joined");
  const callerListen = await listen("A");
  callerListen.json({ type: "call", roomId: ROOM, callId: "x" });
  await callee.next("incoming");
  callee.json({ type: "accept", callId: "x" });
  await caller.next("callee_joined");
  await callerListen.silent();
});

test("수신 대기 연결이 끊겨도 진행 중인 발신은 유지되고, 다시 연결하면 전화를 받는다", async () => {
  await start();
  const { callee, callerListen, caller } = await dial();
  callerListen.terminate();
  callee.json({ type: "accept", callId: "call-1" });
  await caller.next("callee_joined");
  callee.close(1000);
  await caller.next("hangup");

  const again = await listen("B");
  const redial = await listen("A");
  redial.json({ type: "call", roomId: ROOM, callId: "call-2" });
  assert.equal((await again.next("incoming")).callId, "call-2");
});

async function talk() {
  const call = await dial();
  call.callee.json({ type: "accept", callId: "call-1" });
  await call.caller.next("callee_joined");
  return call;
}

/** 연결을 끊고 서버가 알아챌 때까지 기다린다. */
async function drop(ws) {
  const left = app.stats().connections - 1;
  ws.terminate();
  while (app.stats().connections > left) await setTimeout(5);
}

const rejoin = (ws, role) => ws.json({ type: "join", roomId: ROOM, callId: "call-1", role, rejoin: true });

test("통화 중 끊긴 기기가 다시 연결하면 통화를 잇고 밀린 메시지를 받는다", async () => {
  await start();
  const { callee, caller } = await talk();
  await drop(callee);
  caller.json({ type: "offer", callId: "call-1", offer: { sdp: "old" } });
  caller.json({ type: "ice", callId: "call-1", candidate: { candidate: "old" } });
  caller.json({ type: "offer", callId: "call-1", offer: { sdp: "new" } });
  caller.json({ type: "ice", callId: "call-1", candidate: { candidate: "new" } });
  await caller.silent();

  const back = await listen("B");
  rejoin(back, "callee");
  assert.equal((await back.next("joined")).peers, 1);
  assert.equal((await back.next("offer")).offer.sdp, "new");
  assert.equal((await back.next("ice")).candidate.candidate, "new");
  back.json({ type: "answer", callId: "call-1", answer: { sdp: "a" } });
  assert.equal((await caller.next("answer")).answer.sdp, "a");

  await drop(caller);
  await back.silent();
  const callerBack = await connect("A");
  rejoin(callerBack, "caller");
  assert.equal((await callerBack.next("joined")).peers, 1);
  callerBack.json({ type: "offer", callId: "call-1", offer: { sdp: "again" } });
  assert.equal((await back.next("offer")).offer.sdp, "again");
});

test("끊긴 기기가 돌아오지 않으면 통화를 끝낸다", async () => {
  await start({ rejoinMs: 50 });
  const { callee, caller } = await talk();
  callee.terminate();
  assert.equal((await caller.next("hangup")).callId, "call-1");
  assert.equal(app.stats().calls, 0);
});

test("끊긴 사이 통화가 끝났으면 다시 연결할 때 알려 준다", async () => {
  await start();
  const { callee, caller } = await talk();
  await drop(callee);
  caller.json({ type: "hangup", callId: "call-1" });
  await caller.silent();
  const back = await listen("B");
  rejoin(back, "callee");
  assert.equal((await back.next("hangup")).callId, "call-1");
  const callerBack = await connect("A");
  rejoin(callerBack, "caller");
  await callerBack.next("hangup");
  assert.equal(app.stats().calls, 0);
});

test("받은 기기가 끊긴 동안 다른 기기가 통화를 가로채거나 끝낼 수 없다", async () => {
  await start();
  const { callee, caller } = await talk();
  const other = await listen("C");
  await drop(callee);
  other.json({ type: "accept", callId: "call-1" });
  other.json({ type: "reject", callId: "call-1" });
  other.json({ type: "hangup", callId: "call-1" });
  rejoin(other, "callee");
  await other.silent();
  await caller.silent();
  assert.equal(app.stats().calls, 1);
});

test("수락이 사라진 뒤 새 연결로 다시 수락하면 보관한 offer를 받는다", async () => {
  await start();
  const { callee, caller } = await dial();
  caller.json({ type: "offer", callId: "call-1", offer: { sdp: "o" } });
  caller.json({ type: "ice", callId: "call-1", candidate: { candidate: "c1" } });
  await caller.silent();
  // 수락은 서버에 닿지 않았고, 대기 연결이 끊겨 새로 맺었다.
  await drop(callee);
  const back = await listen("B");
  back.json({ type: "accept", callId: "call-1" });
  rejoin(back, "callee");
  await caller.next("callee_joined");
  assert.equal((await back.next("offer")).offer.sdp, "o");
  assert.equal((await back.next("ice")).candidate.candidate, "c1");
  await back.next("joined");
  await back.silent();
  back.json({ type: "answer", callId: "call-1", answer: { sdp: "a" } });
  assert.equal((await caller.next("answer")).answer.sdp, "a");
});

test("같은 연결에서 거듭 수락해도 한 번만 처리한다", async () => {
  await start();
  const { callee, caller } = await dial();
  caller.json({ type: "offer", callId: "call-1", offer: { sdp: "o" } });
  await caller.silent();
  for (let i = 0; i < 3; i++) callee.json({ type: "accept", callId: "call-1" });
  await callee.next("offer");
  await callee.silent();
  await caller.next("callee_joined");
  await caller.silent();
});

test("응답 없는 옛 연결이 남아 있어도 같은 기기의 새 연결이 통화를 이어받는다", async () => {
  await start({ rejoinMs: 50 });
  const { callee, caller } = await dial();
  caller.json({ type: "offer", callId: "call-1", offer: { sdp: "o" } });
  callee.json({ type: "accept", callId: "call-1" });
  await caller.next("callee_joined");
  await callee.next("offer"); // 실제로는 기기에 닿지 않은 offer
  caller.json({ type: "ice", callId: "call-1", candidate: { candidate: "c1" } });
  await callee.next("ice");

  const back = await listen("B");
  back.json({ type: "accept", callId: "call-1" });
  assert.equal((await back.next("offer")).offer.sdp, "o");
  assert.equal((await back.next("ice")).candidate.candidate, "c1");
  // 옛 연결이 나중에 끊겨도 통화는 이어진다.
  await drop(callee);
  await setTimeout(100);
  await caller.silent();
  back.json({ type: "answer", callId: "call-1", answer: { sdp: "a" } });
  assert.equal((await caller.next("answer")).answer.sdp, "a");

  // 답한 offer는 다시 보내지 않는다.
  const again = await listen("B");
  again.json({ type: "accept", callId: "call-1" });
  await again.silent();
});

test("이미 끝난 통화를 수락하면 끝났다고 알린다", async () => {
  await start();
  const { callee, caller } = await dial();
  caller.json({ type: "hangup", callId: "call-1" });
  await callee.next("hangup");
  callee.json({ type: "accept", callId: "call-1" });
  assert.deepEqual(await callee.next("hangup"), { type: "hangup", roomId: ROOM, callId: "call-1" });
  // 대기 중이 아닌 연결과 형식이 틀린 메시지에는 답하지 않는다.
  const other = await connect("C");
  other.json({ type: "accept", callId: "call-1" });
  callee.json({ type: "accept", callId: { a: 1 } });
  await other.silent();
  await callee.silent();
});

test("오래 울려도 서버가 통화를 끝내지 않는다", async () => {
  await start({ rejoinMs: 30, heartbeatMs: 50 });
  const { callee, caller } = await dial();
  await setTimeout(400);
  await callee.silent();
  await caller.silent();
  callee.json({ type: "accept", callId: "call-1" });
  await caller.next("callee_joined");
});

test("큰 메시지, 바이너리, 잦은 메시지는 연결을 닫는다", async () => {
  await start({ messageBurst: 5, messagesPerSecond: 0 });
  const closeCode = async (ws) => (await once(ws, "close"))[0];

  const big = await connect("A");
  big.json({ type: "subscribe", roomId: "x".repeat(70 * 1024) });
  assert.equal(await closeCode(big), 1009);

  const binary = await connect("A");
  binary.send(Buffer.from([1, 2, 3]));
  assert.equal(await closeCode(binary), 1003);

  const flood = await connect("A");
  for (let i = 0; i < 6; i++) flood.json({ type: "unknown" });
  assert.equal(await closeCode(flood), 1008);
});

test("형식이 틀린 메시지는 무시한다", async () => {
  await start();
  const ws = await connect("A");
  for (const raw of ["{", "null", "[]", "1", '{"type":"constructor"}', '{"type":"__proto__"}', '{"type":["call"]}']) {
    ws.send(raw);
  }
  ws.json({ type: "subscribe", roomId: { a: 1 } });
  ws.json({ type: "call", roomId: ROOM, callId: null });
  ws.json({ type: "offer", callId: "none", offer: {} });
  await ws.silent();
  assert.deepEqual(app.stats(), { connections: 1, calls: 0, rooms: 0 });
});

test("기기별, 전체 연결 수를 넘으면 503", async () => {
  await start({ maxConnections: 3, maxConnectionsPerDevice: 2 });
  await connect("A");
  const second = await connect("A");
  const auth = async (device) => ({ Authorization: `Bearer ${await token(device)}` });
  assert.equal(await refusedStatus(await auth("A")), 503);
  await connect("B");
  assert.equal(await refusedStatus(await auth("C")), 503);
  second.close();
  await once(second, "close");
  await connect("C");
});

test("응답하지 않는 연결을 정리한다", async () => {
  await start({ heartbeatMs: 50 });
  const alive = await connect("A");
  const dead = await connect("B", { autoPong: false });
  assert.equal((await once(dead, "close"))[0], 1006);
  while (app.stats().connections > 1) await setTimeout(5);
  assert.equal(alive.readyState, alive.OPEN);
});

test("토큰이 만료되면 연결을 닫는다", async () => {
  await start({ heartbeatMs: 100 });
  const ws = new WebSocket(url(), { headers: { Authorization: `Bearer ${await token("A", { exp: "2s" })}` } });
  clients.push(ws);
  assert.equal((await once(ws, "close"))[0], 1008);
});

test("서버를 닫으면 통화 종료를 알린다", async () => {
  await start();
  const { callee, caller } = await dial();
  callee.json({ type: "accept", callId: "call-1" });
  await caller.next("callee_joined");
  const closing = app.close();
  await callee.next("hangup");
  await caller.next("hangup");
  await closing;
  app = undefined;
});

test("인증 전에 끊어도 서버가 멈추지 않는다", async () => {
  await start();
  const socket = net.connect(app.server.address().port, "127.0.0.1");
  socket.write(
    "GET / HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n" +
      "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n",
  );
  socket.resetAndDestroy();
  await once(socket, "close");
  await connect("A");
});
