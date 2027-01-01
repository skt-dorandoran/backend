# T.mate 백엔드

청각장애인을 위한 AI 통화 앱 **T.mate**의 백엔드 API 서버입니다. (SKT FLY AI 8기 도란도란 1팀)

실시간 자막, 추천 답변, 침묵과 이해 실패 감지, 발화 교정, 음성 클론을 처리합니다. Android 앱은 이 서버를 거쳐 Deepgram, OpenAI, ElevenLabs를 사용합니다. 동작 화면은 [기능 시연 영상](https://www.youtube.com/watch?v=IDYq5XzOaw8) 참고.

## 기능

| 기능 | 설명 | 사용 서비스 |
| --- | --- | --- |
| 실시간 음성 인식 | WebSocket으로 받은 음성을 자막으로 변환하고 한국어 띄어쓰기를 보정 | Deepgram Nova-3, PyKoSpacing 모델 |
| 침묵 감지 | 지정한 시간 동안 말이 없으면 알림 | 자체 구현 |
| 이해 실패 감지 | "다시 말해주세요" 같은 표현이 2회 쌓이면 AI 교정 전환 신호 전송 | 자체 구현 |
| 답변 추천 | 대화 맥락에 맞는 답변 2개를 스트리밍으로 생성 | OpenAI GPT-6 Luna |
| 발화 교정 | 잘못 인식된 발음을 문맥에 맞는 문장으로 복원 | OpenAI GPT-6 Luna |
| 음성 클론 | 음성 샘플로 사용자 목소리 모델 생성, 삭제 | ElevenLabs |
| 음성 합성 | 클론한 목소리로 텍스트를 읽은 WAV 생성 | ElevenLabs Multilingual v2 |
| 1:1 통화 연결 | 앱끼리 통화를 맺는 시그널링 서버와, 직접 연결되지 않을 때 음성을 중계하는 TURN 서버 | ws, coturn |

## 구성

```
Android 앱 ── HTTPS / WSS ──> Nginx Proxy Manager ──> FastAPI (이 저장소)
                                                        ├─ Deepgram    음성 인식
                                                        ├─ OpenAI      답변 추천, 발화 교정
            │                    │                      └─ ElevenLabs  음성 클론, 음성 합성
            │                    └──> signaling (통화 연결)
            └── UDP / TCP 3478 ──> turn (STUN, 음성 중계)
```

| 경로 | 내용 |
| --- | --- |
| `main.py` | 앱 생성, 라우터와 미들웨어 등록 |
| `core/` | 환경변수 설정, 인증, 호출 횟수와 요청 크기 제한 |
| `routers/` | API 경로 |
| `schemas/` | 요청, 응답 형식 |
| `services/` | 기능 구현 |
| `clients/` | Deepgram 연결 |
| `docs/` | [실시간 음성 인식 WebSocket 문서](docs/websocket.md) |
| `signaling/` | [통화 시그널링 서버](signaling/README.md) (Node.js) |
| `turn/` | TURN, STUN 서버 설정과 시험 (coturn) |
| `scripts/` | 띄어쓰기 모델 다운로드 |
| `tests/` | 인증, 클라이언트 IP, TURN 계정, API 문서, 띄어쓰기, AI 오류 처리, 교정 결과 확인 자동 테스트 |
| `deploy/` | 운영 서버의 배포 스크립트 |
| `tools/` | [로컬 테스트 스크립트](tools/README.md) |
| `service-setting/` | 서버 구축 문서 |

데이터베이스는 없습니다. 통화별 이해 실패 횟수와 호출 횟수 기록은 메모리에만 있어서 서버를 재시작하면 초기화됩니다.

## API

HTTP API의 요청, 응답, 오류 형식은 서버 실행 후 아래 주소에서 확인할 수 있습니다.

- Swagger UI: `http://localhost:8000/docs` (오른쪽 위 **Authorize**에 토큰을 넣으면 바로 테스트 가능)
- ReDoc: `http://localhost:8000/redoc`
- OpenAPI 스펙: `http://localhost:8000/openapi.json`

기본은 로컬(`ENV=local`)에서만 열리고, `API_DOCS_ENABLED`로 바꿀 수 있습니다.

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 서버 동작 확인 |
| POST | `/api/v1/auth/register` | 접속 코드로 토큰 발급 |
| POST | `/api/v1/auth/refresh` | 토큰 갱신 |
| WS | `/api/v1/speech/transcribe/ws` | 실시간 음성 인식, 침묵 감지, 이해 실패 감지 |
| POST | `/api/v1/speech/transcribe` | 음성 파일 인식 (SSE 응답, 개발용) |
| GET | `/api/v1/call/ice-servers` | 통화용 STUN, TURN 서버와 1시간짜리 TURN 계정 발급 |
| POST | `/api/v1/ai/generate-response` | 답변 추천 (JSON을 나눠서 전송) |
| POST | `/api/v1/ai/generate-response-static` | 답변 추천 (한 번에 응답) |
| POST | `/api/v1/ai/correct-speech` | 발화 교정 |
| POST | `/api/v1/ai/synthesize-response` | 음성 합성 (WAV 응답) |
| POST | `/api/v1/voice/clone` | 음성 클론 생성 |
| DELETE | `/api/v1/voice/{voiceId}` | 음성 클론 삭제 |

### 인증

`/`, API 문서, 등록 API를 뺀 모든 HTTP와 WebSocket 요청에 `Authorization: Bearer <토큰>` 헤더가 필요합니다.

1. 운영자가 접속 코드를 정해 `AUTH_ACCESS_CODES`에 넣고 사용자에게 전달
2. 앱이 `POST /api/v1/auth/register`에 `{"accessCode": "..."}`를 보내 토큰 발급. 등록할 때마다 새 기기 ID가 토큰에 들어감
3. 토큰 유효 기간은 90일. 만료 전에 `POST /api/v1/auth/refresh`를 호출하면 같은 기기 ID로 새 토큰 발급

오류 응답

- 401: 토큰이 없거나 유효하지 않음 (WebSocket도 연결 전에 거부)
- 429: 호출 횟수 초과, `Retry-After` 헤더 포함 (WebSocket도 연결 전에 거부)
- 403: 다른 기기가 만든 음성 모델을 사용하거나 삭제하려는 경우

**음성 모델**

- 만든 기기에서만 사용, 삭제 가능
- 소유자를 ElevenLabs 음성의 `description`에 저장하므로 직접 수정 금지
- 앱을 다시 등록하면 기기 ID가 바뀌어 음성 모델을 새로 만들어야 함
- 주인이 없어진 모델은 ElevenLabs에서 직접 삭제

**호출 횟수 제한** (한꺼번에 써도 되고, 쓴 만큼 시간이 지나면서 다시 채워짐)

| 대상 | 제한 |
| --- | --- |
| 등록 | IP마다 10분에 10회, 전체 10분에 100회 |
| 음성 클론 생성 | 기기마다 1시간에 20회 |
| 실시간 음성 인식 연결 | 기기마다 1분에 30회 |
| 나머지 API | 기기마다 1분에 120회 |

횟수는 프로세스 메모리에서 셉니다. Uvicorn 워커나 서버를 늘리면 각자 따로 세므로 Redis 같은 공용 저장소로 바꿔야 합니다.

접속 코드를 바꿔도 이미 발급한 토큰은 만료될 때까지 유효합니다. 전부 무효로 만들려면 `AUTH_SECRET`을 바꾸면 되는데, 모든 기기가 다시 등록해야 하고 기존 음성 모델도 쓸 수 없게 됩니다.

### 발화 교정이 내용을 바꾸지 않게 하는 방법

교정한 문장이 시간, 숫자, 요일, 부정("안", "못")을 바꿨거나 받아쓴 글과 소리가 많이 다르면, 서버는 교정 결과 대신 받아쓴 글을 `correctedText`로 돌려주고 `confidence`를 0.2 이하로 낮춥니다(`services/correction_guard.py`). "오우"를 "오후"로 되살리는 것처럼 소리가 비슷하면 받아들입니다. 사람과 장소 이름은 따로 확인하지 않습니다.

지시문이나 모델을 바꿀 때는 [교정 평가](tools/README.md#eval_correctionpy)로 전후를 비교하세요.

### 외부 AI를 쓸 수 없을 때

답변 추천과 발화 교정은 외부 AI가 실패하면 503과 `{"detail": "...", "code": "..."}`, `Retry-After` 헤더로 응답합니다. 429는 이 서버의 호출 횟수 제한에만 씁니다.

| `code` | 원인 | 처리 |
| --- | --- | --- |
| `ai_quota_exceeded` | 사용량이나 크레딧을 다 씀 (402, `insufficient_quota`) | 10분 동안 외부 호출을 멈춤 |
| `ai_unavailable` | 키 거부 (401, 403) | 10분 동안 외부 호출을 멈춤 |
| `ai_unavailable` | 시간 초과, 연결 실패, 5xx 등 | 한 번만 다시 시도 |
| `ai_rate_limited` | 잠깐 호출이 몰림 (429) | 1초 안에 가능하면 한 번만 다시 시도 |

- 외부 서비스가 `Retry-After`를 주면 그 시간을 따름
- 멈춘 시간이 지나면 요청 하나로 확인하고, 성공하면 저절로 재개
- 한 번에 6초, 다시 시도해도 13초 안에 끝남 (앱은 교정 15초, 추천 20초까지 기다림)
- 사용량 소진과 키 거부는 서버 로그에 `ERROR`로 한 번 남음: `docker logs tmate-api 2>&1 | grep -E 'AI (사용량|키|호출)'`

### 실시간 음성 인식

연결 방법과 메시지 형식은 [WebSocket 문서](docs/websocket.md) 참고.

## 구동

먼저 환경변수 파일을 만들고 [인증 값과 API 키](#환경변수)를 채웁니다.

- 인증 값(`AUTH_SECRET`, `AUTH_ACCESS_CODES`)이 없으면 서버가 뜨지 않음
- API 키는 비어 있어도 서버는 뜨지만 해당 기능에서 오류 발생

```bash
cp .env.example .env
```

### Docker

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

`http://localhost:8000`에서 문구가 나오면 정상입니다. 8000번 포트를 이미 쓰고 있으면 `.env`의 `HOST_PORT`를 변경하세요.

### 로컬

Python 3.15 필요

```bash
python3.15 -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt
python scripts/download_spacing_model.py
uvicorn main:app --reload
```

`download_spacing_model.py`는 띄어쓰기 모델(약 2.4MB)을 `models/`에 받는 스크립트로, 처음 한 번만 실행하면 됩니다. 모델이 없으면 서버가 뜨지 않습니다. Docker는 이미지 빌드 때 자동으로 받습니다.

자동 테스트 (외부 API, `.env` 불필요)

```bash
python -m unittest discover -s tests
```

## 환경변수

`.env`는 커밋 금지. 비워 둔 항목은 기본값을 사용합니다.

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `ENV` | `local` | 비어 있거나 `local`이면 `.env` 사용. 운영 배포는 `production` |
| `HOST_PORT` | `8000` | Docker Compose로 띄울 때 여는 포트 |
| `AUTH_SECRET` | 없음 | **비밀 값, 필수.** 토큰 서명 키 (32바이트 이상) |
| `AUTH_ACCESS_CODES` | 없음 | **비밀 값, 필수.** 앱에 입력할 접속 코드 (12자 이상, 쉼표로 구분) |
| `AUTH_ENABLED` | `true` | `false`면 인증 해제. `ENV`가 `local`일 때만 가능 |
| `TRUSTED_PROXY_HOST` | 없음 | `X-Forwarded-For` 헤더를 믿을 프록시의 호스트 이름. 등록 횟수 제한에 쓰는 사용자 IP를 확인하는 용도. 운영 배포 때는 `npm`(Nginx Proxy Manager 컨테이너)이 자동으로 들어가며, 컨테이너의 IP가 바뀌어도 이름으로 다시 찾음 |
| `API_DOCS_ENABLED` | 로컬 `true`, 그 외 `false` | API 문서 화면을 열지 여부 |
| `CORS_ALLOW_ORIGINS` | 없음 | 다른 출처의 웹페이지에서 API를 부를 때 허용할 주소 (쉼표로 구분) |
| `MAX_UPLOAD_MB` | `50` | 업로드 요청 하나의 최대 크기. 파일이 없는 요청은 1MB 고정 |
| `DEEPGRAM_API_KEY` | 없음 | **비밀 값.** 음성 인식에 필요 |
| `DEEPGRAM_MODEL` | `nova-3` | 음성 인식 모델 |
| `DEEPGRAM_LANGUAGE` | `ko` | 인식할 언어 |
| `DEEPGRAM_ENDPOINTING_MS` | `300` | 문장이 끝났다고 판단하는 침묵 시간 (ms) |
| `OPENAI_API_KEY` | 없음 | **비밀 값.** 답변 추천, 발화 교정에 필요 |
| `OPENAI_MODEL` | `gpt-6-luna` | 텍스트 생성 모델. Structured Outputs 지원 필수, 추론 모델이면 `reasoning_effort`의 `none`도 지원 필요 |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI와 호환되는 다른 서비스를 쓸 때의 주소. [NVIDIA 사용](#nvidia-api-사용) 참고 |
| `OPENAI_FALLBACK_API_KEY`<br>`OPENAI_FALLBACK_MODEL` | 없음 | 위 서비스가 실패할 때 쓸 예비 서비스의 **비밀 값**과 모델. 둘 다 넣어야 켜지며, 켜면 대화 글이 이 서비스로도 전송됨 |
| `OPENAI_FALLBACK_BASE_URL` | `https://api.openai.com/v1` | 예비 서비스의 주소 |
| `ELEVENLABS_API_KEY` | 없음 | **비밀 값.** 음성 클론, 음성 합성에 필요 |
| `ELEVENLABS_TTS_MODEL_ID` | `eleven_multilingual_v2` | 음성 합성 모델 |
| `ELEVENLABS_BASE_URL` | `https://api.elevenlabs.io` | ElevenLabs API 주소 |
| `TURN_HOST` | 없음 | TURN 서버의 도메인. 비우면 앱에 빈 ICE 서버 목록을 반환 |
| `TURN_SECRET` | 없음 | **비밀 값.** TURN 단기 계정을 만드는 키 (32자 이상). TURN 서버와 같은 값 사용 |
| `NPM_DB_PASSWORD`<br>`NPM_DB_ROOT_PASSWORD` | `docker-compose-static.yml` 참고 | **비밀 값.** 운영 서버의 Nginx Proxy Manager DB 비밀번호. DB를 처음 만들 때만 적용 |

### 인증 값 생성

```bash
openssl rand -hex 32   # AUTH_SECRET
openssl rand -hex 6    # AUTH_ACCESS_CODES (사용자나 그룹마다 하나씩 만들어 쉼표로 연결)
openssl rand -hex 32   # TURN_SECRET
```

로컬과 운영 서버에는 서로 다른 값을 사용하세요.

### API 키 발급

- **Deepgram**: [콘솔](https://console.deepgram.com)에 로그인 → 프로젝트 선택 → Settings → API Keys → Create a New API Key
- **OpenAI**: [API 키 페이지](https://platform.openai.com/api-keys)에 로그인 → Create new secret key
- **NVIDIA** (OpenAI 대신 쓸 때): [build.nvidia.com](https://build.nvidia.com)에 로그인 → API Keys → Generate API Key
- **ElevenLabs**: [API 키 페이지](https://elevenlabs.io/app/api/api-keys)에 로그인 → 키 생성 (권한을 제한할 때는 음성 합성, 음성(Voices) 읽기/쓰기 허용)

키 전체는 만들 때 한 번만 보이니 바로 `.env`에 저장하세요.

### NVIDIA API 사용

답변 추천과 발화 교정은 OpenAI 대신 NVIDIA API로도 동작합니다. 현재 운영 서버의 설정입니다.

```
OPENAI_API_KEY=(NVIDIA 키)
OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
OPENAI_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b
```

무료 키는 시험용입니다. [약관](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf)에 따라 운영 서비스에 쓰거나 개인정보, 건강정보를 입력할 수 없고, 입력과 출력이 기록되어 NVIDIA의 AI 개선에 쓰일 수 있습니다. 지금은 개발자 본인의 시험에만 쓰며, 다른 사람에게 앱을 배포하기 전에 정식 구독이나 다른 서비스로 바꿔야 합니다.

## 배포

`develop` 브랜치에 푸시하면 GitHub Actions가 바뀐 서비스(API, 시그널링, TURN)만 운영 서버(라즈베리파이)에 자동으로 배포합니다. 서버에서는 빌드하지 않습니다.

```
GitHub Actions (ARM64) ── 이미지 빌드, 테스트 ──SSH──> 운영 서버: 새 컨테이너 실행 → 헬스체크 → 전환
```

- PR에서는 빌드와 테스트만 실행
- 새 컨테이너가 헬스체크를 통과해야 전환. 실패하면 이전 버전을 그대로 유지하고 Actions는 실패로 표시
- 이미지는 커밋 SHA로 구분하고 현재와 직전 버전만 보관
- 전환할 때 그 서비스의 연결은 끊기므로 통화가 없을 때 배포. API는 실시간 음성 인식, 시그널링은 진행 중인 통화, TURN은 중계 중인 통화가 끊김

운영 환경변수는 저장소의 Secrets와 Variables에서 전달합니다. 등록 방법, 되돌리기, 서버 설치는 [GitHub Actions 문서](service-setting/04_github-actions.md) 참고.

- 답변 추천과 발화 교정 모델을 바꿀 때는 Variables에 `OPENAI_MODEL`(다른 서비스면 `OPENAI_BASE_URL`도) 등록 후 재배포
- 배포 문서에 없는 환경변수는 전달되지 않고 기본값으로 동작

## 라이브러리

| 구분 | 이름 | 버전 |
| --- | --- | --- |
| 언어 | Python | 3.15 |
| 웹 서버 | FastAPI / Uvicorn | 0.170.3 / 0.58.0 |
| 데이터 검증, 설정 | Pydantic / pydantic-settings | 2.14.4 / 2.16.4 |
| 인증 토큰 | PyJWT | 2.15.1 |
| 통신 | websockets / HTTPX | 17.4 / 0.29.0 |
| AI SDK | openai / elevenlabs | 3.76.1 / 2.86.0 |
| 띄어쓰기 보정 | NumPy / PyKoSpacing 모델 | 2.6.0 / 0.5 |

라이브러리를 추가하거나 바꿀 때는 `requirements.in`을 수정하고 `requirements.txt`를 다시 생성합니다. 생성 명령은 `requirements.in` 맨 위에 있습니다.

PyKoSpacing 패키지에 필요한 TensorFlow가 Python 3.15를 지원하지 않아, [PyKoSpacing](https://github.com/haven-jeon/PyKoSpacing) 0.5의 모델만 가져와 `services/korean_spacing.py`에서 NumPy로 계산합니다. 모델(GPL-3.0)은 저장소에 넣지 않고, 고정된 커밋의 원본을 받아 SHA-256으로 확인합니다.

## 역할 분담

| 이름 | 담당 |
| --- | --- |
| 한재용 ([rigizer](https://github.com/rigizer)) | 저장소 생성, PR 병합, 1:1 통화용 WebRTC 시그널링과 TURN 서버 |
| 윤수용 ([Richardyun01](https://github.com/Richardyun01)) | 서버 초기 구성과 배포 자동화, 실시간 음성 인식, 음성 클론과 합성, 답변 추천 스트리밍 |
| 윤혜린 ([YOOhyerin](https://github.com/YOOhyerin)) | 답변 추천, 발화 교정, 침묵 감지, 이해 실패 감지 |

## 라이선스

[GPL-3.0](LICENSE)
