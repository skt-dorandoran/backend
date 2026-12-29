# 실시간 음성 인식 WebSocket

통화 음성을 보내면 자막, 침묵 감지, 이해 실패 감지 결과를 실시간으로 받습니다. OpenAPI(Swagger)로 표현할 수 없어 이 문서에 정리합니다.

메시지 형식의 기준은 [`schemas/stt_ws_schema.py`](../schemas/stt_ws_schema.py)이며, 이 문서의 표와 예시가 그 코드와 같은지 자동 테스트로 확인합니다.

## 연결

```
ws://localhost:8000/api/v1/speech/transcribe/ws      로컬
wss://<서버 주소>/api/v1/speech/transcribe/ws        운영
```

### 인증

핸드셰이크 요청에 HTTP API와 같은 헤더를 넣습니다. 토큰을 URL에 넣으면 받지 않습니다.

```
Authorization: Bearer <accessToken>
```

연결을 받지 않을 때는 핸드셰이크에 HTTP 상태 코드로 응답합니다.

| 상태 코드 | 이유 |
| --- | --- |
| 401 | 토큰이 없거나 유효하지 않음 |
| 403 | 쿼리 값의 형식이 틀림 (예: `sample_rate=abc`) |
| 429 | 연결 횟수 초과 (기기마다 1분에 30회). `Retry-After` 헤더에 기다릴 시간(초)이 있음 |

브라우저의 WebSocket은 헤더를 넣을 수 없습니다. 브라우저로 시험하려면 로컬에서 `AUTH_ENABLED=false`로 띄웁니다.

### 쿼리

모두 생략할 수 있습니다.

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `encoding` | `linear16` | 음성 인코딩 |
| `sample_rate` | `16000` | 쓰이지 않음. 첫 메시지의 `sampleRate`가 적용됨 |
| `channels` | `1` | 채널 수 |
| `language` | 서버 설정 (`ko`) | 인식할 언어 |
| `model` | 서버 설정 (`nova-3`) | Deepgram 모델 |

## 보내는 메시지

### 1. 설정

연결한 뒤 첫 메시지로 JSON 텍스트를 보냅니다. `16000`처럼 샘플레이트 숫자만 보내도 됩니다.

<!-- StartMessage -->
```json
{"sampleRate": 16000, "callId": "call_1", "silenceThreshold": 3.0}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `sampleRate` | O | 보낼 음성의 샘플레이트 (Hz) |
| `callId` | | 통화 ID. 이해 실패 횟수를 세는 단위이며 생략하면 서버가 만듭니다. |
| `silenceThreshold` | | 침묵으로 볼 시간 (초). 3 이상이어야 하며, 생략하면 침묵을 감지하지 않습니다. |

### 2. 음성

16bit 리틀 엔디언 PCM(`linear16`)을 바이너리 메시지로 계속 보냅니다.

### 3. 제어 (선택)

<!-- ControlMessage -->
```json
{"type": "finalize"}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `finalize`: 지금까지 보낸 음성을 바로 확정, `keepalive`: 음성 없이 연결 유지 |

다른 텍스트 메시지는 무시합니다.

## 받는 메시지

모두 JSON 텍스트이며 `type`으로 구분합니다.

### interim

인식 중인 문장입니다. 뒤에 오는 메시지로 바뀔 수 있습니다.

<!-- InterimMessage -->
```json
{"type": "interim", "text": "안녕하", "confidence": 0.91, "start": 0.0, "duration": 0.8, "timestamp": "2026-01-01T12:00:00+09:00", "processingTime": 950}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `interim` |
| `text` | O | 인식한 문장 |
| `confidence` | O | 신뢰도 (0~1). `null`일 수 있음 |
| `start` | O | 음성에서 문장이 시작한 위치 (초). `null`일 수 있음 |
| `duration` | O | 문장 길이 (초). `null`일 수 있음 |
| `timestamp` | O | 서버가 보낸 시각 (ISO 8601, KST) |
| `processingTime` | O | 연결한 뒤 지난 시간 (ms) |

### final

확정된 문장입니다. 띄어쓰기를 보정해 보냅니다.

<!-- FinalMessage -->
```json
{"type": "final", "text": "안녕하세요", "confidence": 0.97, "speech_final": true, "start": 0.0, "duration": 1.2, "timestamp": "2026-01-01T12:00:01+09:00", "processingTime": 1480}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `final` |
| `text` | O | 띄어쓰기를 보정한 문장 |
| `confidence` | O | 신뢰도 (0~1). `null`일 수 있음 |
| `speech_final` | O | 말이 끝났다고 판단했는지 여부 |
| `start` | O | 음성에서 문장이 시작한 위치 (초). `null`일 수 있음 |
| `duration` | O | 문장 길이 (초). `null`일 수 있음 |
| `timestamp` | O | 서버가 보낸 시각 (ISO 8601, KST) |
| `processingTime` | O | 연결한 뒤 지난 시간 (ms) |

### comprehension_check

이해 실패 감지 결과입니다. `final`마다 이어서 보냅니다. "다시 말해주세요" 같은 표현이 기준 횟수만큼 쌓이면 `status`가 `alert`, `enableAiCorrection`이 `true`가 됩니다.

<!-- ComprehensionCheckMessage -->
```json
{"type": "comprehension_check", "status": "alert", "callId": "call_1", "keywordMatched": true, "matchedKeywords": ["안 들려요"], "duplicateDetected": null, "failureCount": 2, "threshold": 2, "enableAiCorrection": true, "timestamp": "2026-01-01T12:00:01+09:00"}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `comprehension_check` |
| `status` | O | `ok`: 새로 감지한 표현 없음, `monitoring`: 감지했지만 기준 미만, `alert`: 기준 도달. 형식에는 `error`도 있으나 현재 보내지 않음 |
| `callId` | O | 통화 ID |
| `keywordMatched` | O | 이해 실패 표현이 있는지 여부 |
| `matchedKeywords` | | 감지한 표현. 없으면 `null` |
| `duplicateDetected` | | 10초 안에 같은 표현이 반복되어 세지 않았으면 `true`, 아니면 `null` |
| `failureCount` | O | 지금까지 센 횟수. 기준에 도달하거나 2분 동안 말이 없으면 0부터 다시 셉니다. |
| `threshold` | O | 기준 횟수 |
| `enableAiCorrection` | | 기준에 도달해 AI 교정으로 바꿔야 하면 `true`, 아니면 `null` |
| `timestamp` | O | 판정 시각 (ISO 8601, KST) |

### silence_detected

`silenceThreshold`만큼 말이 없으면 보냅니다. 다시 말할 때까지 한 번만 보냅니다.

<!-- SilenceDetectedMessage -->
```json
{"type": "silence_detected", "silenceDuration": 3.4, "timestamp": "2026-01-01T12:00:05+09:00"}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `silence_detected` |
| `silenceDuration` | O | 말이 없었던 시간 (초) |
| `timestamp` | O | 서버가 보낸 시각 (ISO 8601, KST) |

### error

오류입니다. 보낸 뒤 연결을 끝냅니다.

<!-- ErrorMessage -->
```json
{"type": "error", "text": "음성 인식 처리 중 오류가 발생했습니다"}
```

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `type` | O | `error` |
| `text` | O | 오류 설명 |
| `confidence` | | 서버에 음성 인식 키가 없을 때만 `null`로 들어감 |
| `is_final` | | 위와 같음 |
| `raw` | | 위와 같음 |

## 종료

| 종료 코드 | 상황 |
| --- | --- |
| 1000 | 첫 메시지가 잘못됐거나 서버에 음성 인식 키가 없음. `error`를 먼저 보냄 |
| 1006 | 음성 인식 서비스에 연결하지 못했거나(`error`를 먼저 보냄) 통화 중 연결이 끊김(메시지 없음). 서버가 종료 프레임을 보내지 않으므로 다시 연결하면 됨 |

통화가 끝나면 클라이언트가 `finalize`를 보내고 1000으로 닫습니다. 닫은 뒤에 확정된 문장은 받을 수 없습니다.
