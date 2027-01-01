// 1:1 통화 시그널링 서버. 메시지 형식은 README.md를 참고한다.
import http from "node:http";
import { randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";
import { jwtVerify } from "jose";
import { WebSocketServer } from "ws";

const MIN_SECRET_BYTES = 32;

const DEFAULTS = {
  maxPayload: 64 * 1024, // SDP는 보통 10KB 이하다
  maxConnections: 200,
  // 앱은 수신 대기와 발신에 하나씩 쓴다. 끊긴 연결이 정리되기 전에 다시 연결할 여유를 둔다.
  maxConnectionsPerDevice: 8,
  maxCalls: 100,
  maxRooms: 4,
  maxPendingIce: 64,
  // 연결마다 한 번에 100개, 이후 1초에 20개
  messageBurst: 100,
  messagesPerSecond: 20,
  // 상대가 느려 쌓인 데이터가 이보다 크면 연결을 끊는다
  maxBuffered: 256 * 1024,
  heartbeatMs: 30_000,
  // 통화 중 연결이 끊긴 기기를 기다리는 시간. 앱이 통화를 다시 잇는 시간(30초)과 같다
  rejoinMs: 30_000,
};

/** API(core/auth.py)가 발급한 토큰을 같은 조건(HS256, exp와 sub 필수)으로 확인한다. */
async function authenticate(header, key) {
  const [scheme, token] = (header ?? "").split(" ");
  if (scheme.toLowerCase() !== "bearer" || !token) return null;
  try {
    const { payload } = await jwtVerify(token, key, { algorithms: ["HS256"], requiredClaims: ["exp", "sub"] });
    return payload.sub ? { deviceId: payload.sub, expiresAt: payload.exp * 1000 } : null;
  } catch {
    return null;
  }
}

function refuse(socket, status) {
  const extra = status === 401 ? "WWW-Authenticate: Bearer\r\n" : "";
  socket.once("finish", () => socket.destroy());
  socket.end(
    `HTTP/1.1 ${status} ${http.STATUS_CODES[status]}\r\n${extra}Connection: close\r\nContent-Length: 0\r\n\r\n`,
  );
}

const isId = (value) => typeof value === "string" && value.length > 0 && value.length <= 100;
const toNumber = (value) => (typeof value === "string" ? value.slice(0, 32) : "");
const isObject = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

export function createSignalingServer({ secret, log = console.log, ...overrides }) {
  if (Buffer.byteLength(secret ?? "") < MIN_SECRET_BYTES) {
    throw new Error(`AUTH_SECRET이 없거나 ${MIN_SECRET_BYTES}바이트보다 짧습니다`);
  }
  const key = new TextEncoder().encode(secret);
  const limits = { ...DEFAULTS, ...overrides };

  const subscribers = new Map(); // roomId -> Set<ws>
  const calls = new Map(); // callId -> call
  const deviceConnections = new Map(); // deviceId -> 연결 수

  const server = http.createServer((req, res) => {
    const ok = req.url === "/health";
    res.writeHead(ok ? 200 : 404, { "Content-Type": "text/plain" });
    res.end(ok ? "ok" : "not found");
  });
  const wss = new WebSocketServer({ noServer: true, maxPayload: limits.maxPayload, perMessageDeflate: false });

  server.on("upgrade", async (req, socket, head) => {
    socket.on("error", () => socket.destroy());
    if (req.url.split("?")[0] !== "/") return refuse(socket, 404);
    const device = await authenticate(req.headers.authorization, key);
    if (socket.destroyed) return;
    if (!device) return refuse(socket, 401);
    if (
      wss.clients.size >= limits.maxConnections ||
      (deviceConnections.get(device.deviceId) ?? 0) >= limits.maxConnectionsPerDevice
    ) {
      return refuse(socket, 503);
    }
    wss.handleUpgrade(req, socket, head, (ws) => {
      Object.assign(ws, device, { rooms: new Set(), alive: true, tokens: limits.messageBurst, refilledAt: Date.now() });
      wss.emit("connection", ws);
    });
  });

  function send(ws, message) {
    if (!ws || ws.readyState !== ws.OPEN) return;
    if (ws.bufferedAmount > limits.maxBuffered) return ws.terminate();
    ws.send(JSON.stringify(message));
  }

  /** 벨이 울리는 동안에는 누가 받을지 모르므로 대기 중인 기기 모두에 알린다. */
  function notifyRoom(call, message) {
    for (const ws of subscribers.get(call.roomId) ?? []) {
      if (ws.deviceId !== call.callerDevice) send(ws, message);
    }
  }

  function endCall(call, type, except) {
    calls.delete(call.callId);
    clearTimeout(call.callerTimer);
    clearTimeout(call.calleeTimer);
    const message = { type, roomId: call.roomId, callId: call.callId };
    for (const ws of [call.caller, call.callee]) {
      if (ws !== except) send(ws, message);
    }
    if (type === "hangup" && !call.calleeDevice) notifyRoom(call, message);
    log(`call ended (${type}), active calls: ${calls.size}`);
  }

  function createCall(ws, callId, roomId) {
    if (calls.size >= limits.maxCalls) return null;
    const call = {
      callId,
      roomId,
      caller: ws,
      callee: null,
      callerDevice: ws.deviceId,
      calleeDevice: null,
      pendingOffer: null,
      pendingIce: [],
      deliveredTo: null, // 밀린 메시지를 마지막으로 전달한 연결
      callerTimer: null,
      calleeTimer: null,
    };
    calls.set(callId, call);
    return call;
  }

  /**
   * 전화를 받거나 끊긴 기기가 돌아오면 밀린 메시지를 전달한다.
   * 보낸 연결이 이미 죽어 있을 수 있으므로 answer가 올 때까지 보관했다가, 새 연결로 돌아오면 다시 보낸다.
   */
  function deliverPending(call) {
    if (call.deliveredTo === call.callee) return;
    call.deliveredTo = call.callee;
    if (call.pendingOffer) send(call.callee, call.pendingOffer);
    for (const ice of call.pendingIce) send(call.callee, ice);
    if (!call.pendingOffer) call.pendingIce = [];
  }

  /** 받은 통화는 [limits.rejoinMs] 동안 기다렸다가, 돌아오지 않으면 끝낸다. */
  function detach(call, ws) {
    const side = call.caller === ws ? "caller" : "callee";
    call[side] = null;
    clearTimeout(call[`${side}Timer`]);
    call[`${side}Timer`] = setTimeout(() => endCall(call, "hangup"), limits.rejoinMs);
    log(`${side} disconnected, waiting for rejoin`);
  }

  const handlers = {
    subscribe(ws, { roomId }) {
      if (!isId(roomId) || (!ws.rooms.has(roomId) && ws.rooms.size >= limits.maxRooms)) return;
      if (!subscribers.has(roomId)) subscribers.set(roomId, new Set());
      subscribers.get(roomId).add(ws);
      ws.rooms.add(roomId);
      send(ws, { type: "subscribed", roomId });
    },

    // 앱은 수신 대기 연결로 call을 보내고, 새 연결로 join을 보내 offer와 ICE를 주고받는다.
    call(ws, { roomId, callId = randomUUID(), callerNumber, calleeNumber }) {
      if (!isId(roomId) || !isId(callId)) return;
      let call = calls.get(callId);
      // join이 먼저 도착했으면 그 연결을 유지한다. 다른 기기의 통화는 건드리지 못한다.
      if (call && (call.callerDevice !== ws.deviceId || call.calleeDevice || call.announced)) return;
      if (!call) {
        for (const old of [...calls.values()]) {
          if (old.caller === ws) endCall(old, "hangup", ws);
        }
        call = createCall(ws, callId, roomId);
        if (!call) return send(ws, { type: "rejected", roomId, callId });
      }
      call.announced = true;
      notifyRoom(call, {
        type: "incoming",
        roomId: call.roomId,
        callId,
        callerNumber: toNumber(callerNumber),
        calleeNumber: toNumber(calleeNumber),
      });
    },

    // rejoin은 통화 중 끊겼다가 다시 연결한 경우다. 그 사이 통화가 끝났으면 알려 준다.
    join(ws, { roomId, callId, role, rejoin }) {
      if (!isId(roomId) || !isId(callId)) return;
      let call = calls.get(callId);
      if (rejoin === true && !call) return send(ws, { type: "hangup", roomId, callId });
      if (role === "caller") {
        if (call && call.callerDevice !== ws.deviceId) return;
        call ??= createCall(ws, callId, roomId);
        if (!call) return send(ws, { type: "rejected", roomId, callId });
        call.caller = ws;
        clearTimeout(call.callerTimer);
      } else if (role === "callee" && call?.calleeDevice === ws.deviceId) {
        call.callee = ws;
        clearTimeout(call.calleeTimer);
      } else {
        return;
      }
      send(ws, { type: "joined", roomId, peers: call.calleeDevice ? 1 : 0 });
      if (role === "callee") deliverPending(call);
    },

    // 앱은 연결될 때까지 accept를 거듭 보낸다. 받은 기기가 새 연결로 보내면 그 연결로 옮긴다.
    accept(ws, { callId }) {
      if (!isId(callId) || ws.rooms.size === 0) return;
      const call = calls.get(callId);
      if (!call) return send(ws, { type: "hangup", roomId: [...ws.rooms][0], callId });
      if (call.callerDevice === ws.deviceId || !ws.rooms.has(call.roomId)) return;
      if (call.calleeDevice) {
        if (call.calleeDevice !== ws.deviceId || call.callee === ws) return;
        call.callee = ws;
        clearTimeout(call.calleeTimer);
        deliverPending(call);
        return log("callee moved to a new connection");
      }
      call.callee = ws;
      call.calleeDevice = ws.deviceId;
      send(call.caller, { type: "callee_joined", callId });
      deliverPending(call);
      log(`call accepted, active calls: ${calls.size}`);
    },

    reject(ws, { callId }) {
      const call = calls.get(callId);
      if (!call) return;
      const allowed = call.calleeDevice ? call.callee === ws : ws.rooms.has(call.roomId) && call.callerDevice !== ws.deviceId;
      if (allowed) endCall(call, "rejected", ws);
    },

    // 앱은 신호가 빠지지 않도록 두 연결 모두로 hangup을 보낸다. 같은 기기의 연결이면 받아들인다.
    hangup(ws, { callId }) {
      const call = calls.get(callId);
      if (call && [call.callerDevice, call.calleeDevice].includes(ws.deviceId)) endCall(call, "hangup", ws);
    },

    offer(ws, msg) {
      const call = calls.get(msg.callId);
      if (call?.caller !== ws || !isObject(msg.offer)) return;
      const message = { type: "offer", roomId: call.roomId, callId: call.callId, offer: msg.offer };
      call.pendingOffer = message;
      call.pendingIce = []; // 앞서 모은 ICE는 이전 offer의 것이다
      send(call.callee, message);
    },

    answer(ws, msg) {
      const call = calls.get(msg.callId);
      if (!call || call.callee !== ws || !isObject(msg.answer)) return;
      call.pendingOffer = null;
      call.pendingIce = [];
      send(call.caller, { type: "answer", roomId: call.roomId, callId: call.callId, answer: msg.answer });
    },

    ice(ws, msg) {
      const call = calls.get(msg.callId);
      if (!call || !isObject(msg.candidate)) return;
      const message = { type: "ice", roomId: call.roomId, callId: call.callId, candidate: msg.candidate };
      if (call.callee === ws) return send(call.caller, message);
      if (call.caller !== ws) return;
      send(call.callee, message);
      const waiting = !call.callee || call.pendingOffer;
      if (waiting && call.pendingIce.length < limits.maxPendingIce) call.pendingIce.push(message);
    },
  };

  function takeToken(ws) {
    const now = Date.now();
    ws.tokens = Math.min(
      limits.messageBurst,
      ws.tokens + ((now - ws.refilledAt) / 1000) * limits.messagesPerSecond,
    );
    ws.refilledAt = now;
    if (ws.tokens < 1) return false;
    ws.tokens -= 1;
    return true;
  }

  wss.on("connection", (ws) => {
    deviceConnections.set(ws.deviceId, (deviceConnections.get(ws.deviceId) ?? 0) + 1);

    ws.on("pong", () => {
      ws.alive = true;
    });
    // 너무 큰 메시지나 잘못된 프레임은 ws가 알맞은 코드로 연결을 닫는다.
    ws.on("error", (error) => log(`connection error: ${error.code ?? error.name}`));

    ws.on("message", (data, isBinary) => {
      if (ws.readyState !== ws.OPEN) return;
      if (!takeToken(ws)) return ws.close(1008, "too many messages");
      if (isBinary) return ws.close(1003, "text only");
      let msg;
      try {
        msg = JSON.parse(data.toString());
      } catch {
        return;
      }
      if (isObject(msg) && Object.hasOwn(handlers, msg.type)) handlers[msg.type](ws, msg);
    });

    ws.on("close", (code) => {
      const left = deviceConnections.get(ws.deviceId) - 1;
      if (left > 0) deviceConnections.set(ws.deviceId, left);
      else deviceConnections.delete(ws.deviceId);
      for (const roomId of ws.rooms) {
        const room = subscribers.get(roomId);
        room.delete(ws);
        if (room.size === 0) subscribers.delete(roomId);
      }
      for (const call of [...calls.values()]) {
        if (call.caller !== ws && call.callee !== ws) continue;
        // 앱이 스스로 닫았거나(1000) 아직 받지 않은 전화면 바로 끝낸다.
        if (code === 1000 || !call.calleeDevice) endCall(call, "hangup", ws);
        else detach(call, ws);
      }
    });
  });

  // 응답 없이 끊긴 연결과 토큰이 만료된 연결을 정리한다. 프록시의 유휴 시간 제한도 막아 준다.
  const heartbeat = setInterval(() => {
    for (const ws of wss.clients) {
      if (!ws.alive) {
        ws.terminate();
      } else if (ws.expiresAt <= Date.now()) {
        ws.close(1008, "token expired");
        ws.alive = false;
      } else {
        ws.alive = false;
        ws.ping();
      }
    }
  }, limits.heartbeatMs);

  return {
    server,
    stats: () => ({ connections: wss.clients.size, calls: calls.size, rooms: subscribers.size }),
    /** 통화 중인 기기에 종료를 알리고 닫는다. 앱은 수신 대기 연결을 다시 맺는다. */
    async close() {
      clearInterval(heartbeat);
      for (const call of [...calls.values()]) endCall(call, "hangup");
      const closed = new Promise((resolve) => server.close(resolve));
      for (const ws of wss.clients) ws.close(1001, "server restarting");
      const timer = setTimeout(() => wss.clients.forEach((ws) => ws.terminate()), 3000);
      await closed;
      clearTimeout(timer);
    },
  };
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const app = createSignalingServer({ secret: process.env.AUTH_SECRET });
  const port = Number(process.env.PORT || 8080);
  app.server.listen(port, () => console.log(`signaling server listening on :${port}`));
  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.once(signal, async () => {
      await app.close();
      process.exit(0);
    });
  }
}
