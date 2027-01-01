# 통화 시그널링 서버

두 앱이 WebRTC로 통화를 맺을 때 필요한 정보(offer, answer, ICE)를 전달합니다. 음성은 지나가지 않습니다.

## 연결

```
wss://tmate-ws.rigizer.duckdns.org
Authorization: Bearer <accessToken>
```

API가 발급한 토큰을 `AUTH_SECRET`으로 똑같이 검사합니다. 연결을 받지 않을 때는 HTTP 상태 코드로 응답합니다.

| 상태 코드 | 이유 |
| --- | --- |
| 401 | 토큰이 없거나 유효하지 않음 |
| 503 | 연결 수 초과 (기기마다 8개, 전체 200개) |

연결된 뒤에는 아래 경우에 닫습니다.

| 종료 코드 | 이유 |
| --- | --- |
| 1001 | 서버 재시작 |
| 1003 | 텍스트가 아닌 메시지 |
| 1008 | 메시지를 너무 자주 보냄 (한꺼번에 100개, 이후 1초에 20개) 또는 토큰 만료 |
| 1009 | 64KB를 넘는 메시지 |

30초마다 ping을 보내고 다음 차례까지 응답이 없으면 끊습니다.

## 통화 순서

| 순서 | 보내는 쪽 | 메시지 | 받는 쪽 |
| --- | --- | --- | --- |
| 1 | 수신자 | `subscribe` {roomId} | 서버가 `subscribed` 응답 |
| 2 | 발신자 | `call` {roomId, callId, callerNumber, calleeNumber} | 대기 중인 기기에 `incoming` |
| 3 | 발신자 (새 연결) | `join` {roomId, callId, role: "caller"} | 서버가 `joined` 응답 |
| 4 | 수신자 | `accept` {callId} 또는 `reject` {callId} | 발신자에게 `callee_joined` 또는 `rejected` |
| 5 | 발신자 | `offer` {callId, offer} | 수신자. 받기 전이면 보관했다가 전달 |
| 6 | 수신자 | `answer` {callId, answer} | 발신자 |
| 7 | 양쪽 | `ice` {callId, candidate} | 상대방 |
| 8 | 양쪽 | `hangup` {callId} | 상대방 |

통화 중에 연결이 끊기면 30초 동안 기다립니다. 다시 연결한 기기는 `join` {roomId, callId, role: "caller" 또는 "callee", rejoin: true}를 보냅니다.

| 상황 | 서버의 처리 |
| --- | --- |
| 30초 안에 돌아옴 | `joined`로 응답하고, 수신자에게는 그 사이 온 마지막 offer와 ICE를 전달 |
| 돌아오지 않음 | 상대방에게 `hangup` |
| 돌아왔는데 통화가 이미 끝남 | `hangup`으로 응답 |
| 30초 안에 돌아왔는데 마지막 offer에 아직 답하지 않음 | 그 offer와 ICE를 새 연결로 다시 전달 |
| 벨이 울리는 중에 끊김, 앱이 직접 연결을 닫음(1000) | 기다리지 않고 바로 `hangup` |

`accept`는 여러 번 보내도 됩니다. 앱은 통화가 연결될 때까지 거듭 보냅니다.

| 상황 | 서버의 처리 |
| --- | --- |
| 같은 연결에서 거듭 보냄 | 무시 |
| 받은 기기가 새 연결로 보냄 | 통화를 새 연결로 옮기고 답하지 않은 offer와 ICE를 전달 |
| 다른 기기가 이미 받음 | 무시 |
| 통화가 이미 끝남 | `hangup`으로 응답 |

- 모든 메시지는 `type`이 있는 JSON입니다. 형식이 틀리거나 통화 참여자가 아니면 무시합니다.
- 통화는 전화를 건 기기와 받은 기기에 묶여 있어 다른 기기가 끼어들거나 끊을 수 없습니다.
- `incoming`은 같은 `roomId`에서 대기 중인 모든 기기에 가고, 앱이 자기 번호인지 확인합니다.

## 실행

```bash
npm ci
npm test
AUTH_SECRET=<API와 같은 값> npm start   # 포트 8080 (PORT로 변경)
```

`GET /health`가 `ok`를 반환하면 정상입니다.
