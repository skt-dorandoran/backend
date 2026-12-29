# T.mate 백엔드

청각장애인을 위한 AI 통화 앱 **T.mate**의 백엔드 API 서버입니다. (SKT FLY AI 8기 도란도란 1팀)

상대방의 말을 실시간 자막으로 바꾸고, 답변을 추천하고, 사용자의 목소리를 복제한 음성으로 대신 말해 줍니다. Android 앱이 이 서버를 거쳐 Deepgram, OpenAI, ElevenLabs를 사용합니다.

[기능 시연 영상](https://www.youtube.com/watch?v=IDYq5XzOaw8)(2026년 2월 버전)에 나오는 실시간 자막, 추천 답변, 침묵과 이해 실패 감지, 발화 교정, 음성 클론을 이 서버가 처리합니다. 영상에는 이후 추가된 접속 코드 등록이 나오지 않으며, 당시 텍스트 생성 모델은 GPT-4o였습니다.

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

## 구성

```
Android 앱 ── HTTPS / WSS ──> Nginx Proxy Manager ──> FastAPI (이 저장소)
                                                        ├─ Deepgram    음성 인식
                                                        ├─ OpenAI      답변 추천, 발화 교정
                                                        └─ ElevenLabs  음성 클론, 음성 합성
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
| `scripts/` | 띄어쓰기 모델 다운로드 |
| `tests/` | 인증, API 문서, 띄어쓰기 자동 테스트 |
| `tools/` | [로컬 테스트 스크립트](tools/README.md) |
| `service-setting/` | 서버 구축 문서 |

데이터베이스는 없습니다. 통화별 이해 실패 횟수와 호출 횟수 제한 기록은 메모리에만 두므로 서버를 재시작하면 초기화됩니다.

## API

서버를 띄운 뒤 아래 주소에서 HTTP API의 요청, 응답, 오류 형식을 볼 수 있습니다. Swagger UI에서는 오른쪽 위 **Authorize**에 토큰을 넣고 바로 시험할 수 있습니다.

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`
- OpenAPI 스펙: `http://localhost:8000/openapi.json`

로컬(`ENV=local`)에서만 기본으로 열립니다. 다른 환경에서 열거나 로컬에서 닫으려면 `API_DOCS_ENABLED`를 지정합니다.

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 서버 동작 확인 |
| POST | `/api/v1/auth/register` | 접속 코드로 토큰 발급 |
| POST | `/api/v1/auth/refresh` | 토큰 갱신 |
| WS | `/api/v1/speech/transcribe/ws` | 실시간 음성 인식, 침묵 감지, 이해 실패 감지 |
| POST | `/api/v1/speech/transcribe` | 음성 파일 인식 (SSE 응답, 개발용) |
| POST | `/api/v1/ai/generate-response` | 답변 추천 (JSON을 나눠서 전송) |
| POST | `/api/v1/ai/generate-response-static` | 답변 추천 (한 번에 응답) |
| POST | `/api/v1/ai/correct-speech` | 발화 교정 |
| POST | `/api/v1/ai/synthesize-response` | 음성 합성 (WAV 응답) |
| POST | `/api/v1/voice/clone` | 음성 클론 생성 |
| DELETE | `/api/v1/voice/{voiceId}` | 음성 클론 삭제 |

### 인증

`/`, API 문서, 등록 API를 뺀 모든 HTTP와 WebSocket 요청에 `Authorization: Bearer <토큰>` 헤더가 필요합니다.

1. 운영자가 접속 코드를 정해 `AUTH_ACCESS_CODES`에 넣고 사용자에게 알려 줍니다.
2. 앱이 `POST /api/v1/auth/register`에 `{"accessCode": "..."}`를 보내면 토큰을 받습니다. 서버는 등록할 때마다 새 기기 ID를 만들어 토큰에 넣습니다.
3. 토큰은 90일 동안 유효합니다. 만료되기 전에 `POST /api/v1/auth/refresh`를 부르면 기기 ID가 같은 새 토큰을 받습니다.

토큰이 없거나 유효하지 않으면 401, 호출 횟수를 넘으면 429와 `Retry-After` 헤더를 반환합니다. WebSocket도 연결 전에 같은 상태 코드로 거부합니다.

**음성 모델**은 만든 기기만 쓰고 지울 수 있으며, 아니면 403을 반환합니다. 소유자는 ElevenLabs 음성의 `description`에 저장하므로 이 값을 직접 고치면 안 됩니다. 앱을 다시 등록하면 기기 ID가 바뀌어 이전 음성 모델을 쓸 수 없으니 새로 만들어야 합니다. 주인이 없어진 모델은 ElevenLabs에서 직접 지웁니다.

**호출 횟수 제한**은 아래와 같습니다. 짧은 시간에 몰아서 써도 되고, 쓴 만큼 시간이 지나면서 다시 채워집니다.

| 대상 | 제한 |
| --- | --- |
| 등록 | IP마다 10분에 10회, 전체 10분에 100회 |
| 음성 클론 생성 | 기기마다 1시간에 20회 |
| 실시간 음성 인식 연결 | 기기마다 1분에 30회 |
| 나머지 API | 기기마다 1분에 120회 |

횟수는 서버 프로세스의 메모리에서 셉니다. Uvicorn 워커나 서버를 여러 개로 늘리면 각각 따로 세어 제한이 그만큼 느슨해지므로, 그때는 Redis 같은 공용 저장소로 바꿔야 합니다.

접속 코드를 바꿔도 이미 발급한 토큰은 만료될 때까지 유효합니다. 모든 토큰을 바로 무효로 만들려면 `AUTH_SECRET`을 바꿉니다. 이때 모든 기기가 다시 등록해야 하고 기존 음성 모델은 쓸 수 없게 됩니다.

### 실시간 음성 인식

WebSocket으로 음성을 보내면 자막, 침묵 감지, 이해 실패 감지 결과를 받습니다. 연결 방법과 메시지 형식은 [WebSocket 문서](docs/websocket.md)에 있습니다.

## 구동

먼저 환경변수 파일을 만들고 [인증 값과 API 키](#환경변수)를 채웁니다. 인증 값(`AUTH_SECRET`, `AUTH_ACCESS_CODES`)이 없으면 서버가 뜨지 않습니다. API 키는 비어 있어도 서버가 뜨지만 해당 기능은 오류를 반환합니다.

```bash
cp .env.example .env
```

### Docker

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

`http://localhost:8000`에 접속해 문구가 나오면 정상입니다. 8000번 포트를 이미 쓰고 있다면 `.env`의 `HOST_PORT`를 바꿉니다.

### 로컬

Python 3.15가 필요합니다.

```bash
python3.15 -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt
python scripts/download_spacing_model.py
uvicorn main:app --reload
```

`download_spacing_model.py`는 띄어쓰기 모델(약 2.4MB)을 `models/`에 받습니다. 한 번만 실행하면 되고, 모델이 없으면 서버가 뜨지 않습니다. Docker에서는 이미지를 빌드할 때 받습니다.

자동 테스트는 외부 API와 `.env` 없이 실행할 수 있습니다.

```bash
python -m unittest discover -s tests
```

## 환경변수

`.env`는 저장소에 올리지 않습니다. 비워 둔 항목은 기본값을 사용합니다.

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `ENV` | `local` | 비어 있거나 `local`이면 `.env`를 읽습니다. 운영 배포에서는 `production`입니다. |
| `HOST_PORT` | `8000` | Docker Compose로 띄울 때 여는 포트 |
| `AUTH_SECRET` | 없음 | **비밀 값, 필수.** 토큰 서명 키 (32바이트 이상) |
| `AUTH_ACCESS_CODES` | 없음 | **비밀 값, 필수.** 앱에 입력할 접속 코드 (12자 이상, 쉼표로 구분) |
| `AUTH_ENABLED` | `true` | `false`면 인증을 끕니다. `ENV`가 `local`일 때만 끌 수 있습니다. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1` | `X-Forwarded-For` 헤더를 믿을 프록시의 IP나 대역 (Uvicorn 설정). 운영 배포에서는 배포 시점에 같은 Docker 네트워크에 있는 컨테이너(Nginx Proxy Manager)의 IP를 자동으로 넣습니다. 그 IP가 바뀌면 모든 사용자가 등록 횟수 제한을 함께 쓰게 되므로 다시 배포합니다. |
| `API_DOCS_ENABLED` | 로컬 `true`, 그 외 `false` | API 문서 화면을 열지 여부 |
| `CORS_ALLOW_ORIGINS` | 없음 | 다른 출처의 웹페이지에서 API를 부를 때 허용할 주소 (쉼표로 구분) |
| `MAX_UPLOAD_MB` | `50` | 업로드 요청 하나의 최대 크기. 파일이 없는 요청은 1MB로 고정입니다. |
| `DEEPGRAM_API_KEY` | 없음 | **비밀 값.** 음성 인식에 필요 |
| `DEEPGRAM_MODEL` | `nova-3` | 음성 인식 모델 |
| `DEEPGRAM_LANGUAGE` | `ko` | 인식할 언어 |
| `DEEPGRAM_ENDPOINTING_MS` | `300` | 문장이 끝났다고 판단하는 침묵 시간 (ms) |
| `OPENAI_API_KEY` | 없음 | **비밀 값.** 답변 추천, 발화 교정에 필요 |
| `OPENAI_MODEL` | `gpt-6-luna` | 텍스트 생성 모델. Structured Outputs를 지원해야 하고, 추론 모델이면 `reasoning_effort`의 `none`도 지원해야 합니다. |
| `ELEVENLABS_API_KEY` | 없음 | **비밀 값.** 음성 클론, 음성 합성에 필요 |
| `ELEVENLABS_TTS_MODEL_ID` | `eleven_multilingual_v2` | 음성 합성 모델 |
| `ELEVENLABS_BASE_URL` | `https://api.elevenlabs.io` | ElevenLabs API 주소 |
| `NPM_DB_PASSWORD`<br>`NPM_DB_ROOT_PASSWORD` | `docker-compose-static.yml` 참고 | **비밀 값.** 운영 서버의 Nginx Proxy Manager DB 비밀번호. DB를 처음 만들 때만 적용됩니다. |

### 인증 값 생성

```bash
openssl rand -hex 32   # AUTH_SECRET
openssl rand -hex 6    # AUTH_ACCESS_CODES (사용자나 그룹마다 하나씩 만들어 쉼표로 연결)
```

로컬과 운영 서버에는 서로 다른 값을 씁니다.

### API 키 발급

- **Deepgram**: [콘솔](https://console.deepgram.com)에 로그인 → 프로젝트 선택 → Settings → API Keys → Create a New API Key
- **OpenAI**: [API 키 페이지](https://platform.openai.com/api-keys)에 로그인 → Create new secret key
- **ElevenLabs**: [API 키 페이지](https://elevenlabs.io/app/api/api-keys)에 로그인 → 키 생성. 권한을 제한한다면 음성 합성과 음성(Voices) 읽기/쓰기를 허용해야 합니다.

키는 만들 때 한 번만 전체가 표시되므로 바로 `.env`에 저장합니다.

## 배포

`develop` 브랜치에 푸시하면 [GitHub Actions](.github/workflows/deploy-api.yml)가 서버에 접속해 이미지를 새로 빌드하고 컨테이너를 교체합니다. 배포에서는 `.env` 대신 저장소의 Actions Secrets와 Variables를 사용합니다.

- Secrets: `SERVER_HOST`, `SERVER_USERNAME`, `SERVER_KEY`, `AUTH_SECRET`, `AUTH_ACCESS_CODES`, `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, `ELEVENLABS_API_KEY`
- Variables: `APP_DIR`, `TARGET_BRANCH`, `REPO_URL`, `CONTAINER_NAME`, `IMAGE_NAME`, `CONTEXT_DIR`, `DEEPGRAM_MODEL`, `DEEPGRAM_LANGUAGE`, `DEEPGRAM_ENDPOINTING_MS`, `OPENAI_MODEL`, `ELEVENLABS_TTS_MODEL_ID`, `ELEVENLABS_BASE_URL`

Variables 중 모델과 언어, 시간, 주소 항목은 등록하지 않으면 코드 기본값을 씁니다. 답변 추천과 발화 교정에 쓰는 모델을 바꾸려면 `OPENAI_MODEL`을 등록하고 다시 배포합니다.

여기에 없는 환경변수는 배포에 전달되지 않아 기본값으로 동작합니다.

새 이미지를 먼저 빌드하고 성공했을 때만 컨테이너를 교체하므로, 서비스가 멈추는 시간은 새 컨테이너가 뜨는 동안뿐입니다. 새 컨테이너가 2분 안에 헬스체크를 통과하지 못하면 이전 컨테이너로 되돌리고 배포를 실패로 끝냅니다. 직전 이미지는 `<IMAGE_NAME>:previous`로 하나만 남깁니다. `APP_DIR`은 배포할 때마다 지우고 다시 받는 폴더이므로 배포 전용으로 지정해야 합니다.

서버 구축 문서: [AWS Lightsail](service-setting/01_aws-lightsail.md), [Docker](service-setting/02_docker.md), [Nginx Proxy Manager](service-setting/03_nginx-proxy-manager.md)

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

직접 쓰는 라이브러리는 `requirements.in`에 적고, `requirements.txt`는 그 파일로 생성합니다. 생성 명령은 `requirements.in` 첫머리에 있습니다.

띄어쓰기는 [PyKoSpacing](https://github.com/haven-jeon/PyKoSpacing) 0.5의 모델을 `services/korean_spacing.py`에서 NumPy로 직접 계산합니다. PyKoSpacing 패키지에 필요한 TensorFlow가 Python 3.15를 지원하지 않기 때문입니다. 모델은 GPL-3.0이며 저장소에 넣지 않고, 고정된 커밋의 원본을 받아 SHA-256으로 확인합니다.

## 역할 분담

커밋 이력을 기준으로 정리했습니다.

| 이름 | 담당 |
| --- | --- |
| 한재용 ([rigizer](https://github.com/rigizer)) | 저장소 생성, PR 병합, 1:1 통화용 WebRTC 시그널링과 TURN 서버(`feature/virtual-phonecall` 브랜치) |
| 윤수용 ([Richardyun01](https://github.com/Richardyun01)) | 서버 초기 구성과 배포 자동화, 실시간 음성 인식, 음성 클론과 합성, 답변 추천 스트리밍 |
| 윤혜린 ([YOOhyerin](https://github.com/YOOhyerin)) | 답변 추천, 발화 교정, 침묵 감지, 이해 실패 감지 |

## 라이선스

[GPL-3.0](LICENSE)
