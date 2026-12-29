# T.mate 백엔드

청각장애인을 위한 AI 통화 앱 **T.mate**의 백엔드 API 서버입니다. (SKT FLY AI 8기 도란도란 1팀)

상대방의 말을 실시간 자막으로 바꾸고, 답변을 추천하고, 사용자의 목소리를 복제한 음성으로 대신 말해 줍니다. Android 앱이 이 서버를 거쳐 Deepgram, OpenAI, ElevenLabs를 사용합니다.

## 기능

| 기능 | 설명 | 사용 서비스 |
| --- | --- | --- |
| 실시간 음성 인식 | WebSocket으로 받은 음성을 자막으로 변환하고 한국어 띄어쓰기를 보정 | Deepgram Nova-3, PyKoSpacing |
| 침묵 감지 | 지정한 시간 동안 말이 없으면 알림 | 자체 구현 |
| 이해 실패 감지 | "다시 말해주세요" 같은 표현이 2회 쌓이면 AI 교정 전환 신호 전송 | 자체 구현 |
| 답변 추천 | 대화 맥락에 맞는 답변 2개를 스트리밍으로 생성 | OpenAI GPT-4o |
| 발화 교정 | 잘못 인식된 발음을 문맥에 맞는 문장으로 복원 | OpenAI GPT-4o |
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
| `core/` | 환경변수 설정, 요청 크기 제한 |
| `routers/` | API 경로 |
| `schemas/` | 요청, 응답 형식 |
| `services/` | 기능 구현 |
| `clients/` | Deepgram 연결 |
| `tools/` | [로컬 테스트 스크립트](tools/README.md) |
| `service-setting/` | 서버 구축 문서 |

데이터베이스는 없습니다. 통화별 이해 실패 횟수만 메모리에 두므로 서버를 재시작하면 초기화됩니다.

## API

서버를 띄운 뒤 `http://localhost:8000/docs`에서 HTTP API의 전체 형식을 볼 수 있습니다.

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 서버 동작 확인 |
| WS | `/api/v1/speech/transcribe/ws` | 실시간 음성 인식, 침묵 감지, 이해 실패 감지 |
| POST | `/api/v1/speech/transcribe` | 음성 파일 인식 (SSE 응답, 개발용) |
| POST | `/api/v1/ai/generate-response` | 답변 추천 (JSON을 나눠서 전송) |
| POST | `/api/v1/ai/generate-response-static` | 답변 추천 (한 번에 응답) |
| POST | `/api/v1/ai/correct-speech` | 발화 교정 |
| POST | `/api/v1/ai/synthesize-response` | 음성 합성 (WAV 응답) |
| POST | `/api/v1/voice/clone` | 음성 클론 생성 |
| DELETE | `/api/v1/voice/{voiceId}` | 음성 클론 삭제 |

모든 API에는 아직 인증이 없습니다. 서버 주소를 아는 사람은 누구나 호출할 수 있습니다.

### 실시간 음성 인식

1. 연결한 뒤 첫 메시지로 설정을 JSON 텍스트로 보냅니다.
    ```json
    {"sampleRate": 16000, "callId": "call_1", "silenceThreshold": 3.0}
    ```
    `callId`와 `silenceThreshold`(3초 이상)는 생략할 수 있습니다. `silenceThreshold`를 빼면 침묵을 감지하지 않습니다.
2. 16bit 모노 PCM 음성을 바이너리로 계속 보냅니다.
3. 필요하면 `{"type": "finalize"}`(남은 음성 즉시 인식)나 `{"type": "keepalive"}`를 보냅니다.

서버가 보내는 메시지는 `type`으로 구분합니다.

| type | 내용 |
| --- | --- |
| `interim` | 인식 중인 문장 |
| `final` | 확정된 문장 |
| `comprehension_check` | 이해 실패 감지 결과. `final`마다 전송하며, 기준에 도달하면 `enableAiCorrection`이 `true` |
| `silence_detected` | 침묵 감지 |
| `error` | 오류 |

## 구동

먼저 환경변수 파일을 만들고 [API 키](#환경변수)를 채웁니다. 키가 비어 있어도 서버는 뜨지만 해당 기능은 오류를 반환합니다.

```bash
cp .env.example .env
```

### Docker

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

`http://localhost:8000`에 접속해 문구가 나오면 정상입니다. 8000번 포트를 이미 쓰고 있다면 `.env`의 `HOST_PORT`를 바꿉니다. TensorFlow가 포함되어 첫 빌드는 오래 걸립니다.

### 로컬

Python 3.14가 필요합니다. TensorFlow가 아직 3.15를 지원하지 않습니다.

```bash
python3.14 -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
```

## 환경변수

`.env`는 저장소에 올리지 않습니다. 비워 둔 항목은 기본값을 사용합니다.

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `ENV` | `local` | 비어 있거나 `local`이면 `.env`를 읽습니다. 운영 배포에서는 `production`입니다. |
| `HOST_PORT` | `8000` | Docker Compose로 띄울 때 여는 포트 |
| `CORS_ALLOW_ORIGINS` | 없음 | 다른 출처의 웹페이지에서 API를 부를 때 허용할 주소 (쉼표로 구분) |
| `MAX_UPLOAD_MB` | `50` | 업로드 요청 하나의 최대 크기. 파일이 없는 요청은 1MB로 고정입니다. |
| `DEEPGRAM_API_KEY` | 없음 | **비밀 값.** 음성 인식에 필요 |
| `DEEPGRAM_MODEL` | `nova-3` | 음성 인식 모델 |
| `DEEPGRAM_LANGUAGE` | `ko` | 인식할 언어 |
| `DEEPGRAM_ENDPOINTING_MS` | `300` | 문장이 끝났다고 판단하는 침묵 시간 (ms) |
| `OPENAI_API_KEY` | 없음 | **비밀 값.** 답변 추천, 발화 교정에 필요 |
| `OPENAI_MODEL` | `gpt-4o` | 텍스트 생성 모델 |
| `ELEVENLABS_API_KEY` | 없음 | **비밀 값.** 음성 클론, 음성 합성에 필요 |
| `ELEVENLABS_TTS_MODEL_ID` | `eleven_multilingual_v2` | 음성 합성 모델 |
| `ELEVENLABS_BASE_URL` | `https://api.elevenlabs.io` | ElevenLabs API 주소 |
| `NPM_DB_PASSWORD`<br>`NPM_DB_ROOT_PASSWORD` | `docker-compose-static.yml` 참고 | **비밀 값.** 운영 서버의 Nginx Proxy Manager DB 비밀번호. DB를 처음 만들 때만 적용됩니다. |

### API 키 발급

- **Deepgram**: [콘솔](https://console.deepgram.com)에 로그인 → 프로젝트 선택 → Settings → API Keys → Create a New API Key
- **OpenAI**: [API 키 페이지](https://platform.openai.com/api-keys)에 로그인 → Create new secret key
- **ElevenLabs**: [API 키 페이지](https://elevenlabs.io/app/api/api-keys)에 로그인 → 키 생성. 권한을 제한한다면 음성 합성과 음성(Voices) 읽기/쓰기를 허용해야 합니다.

키는 만들 때 한 번만 전체가 표시되므로 바로 `.env`에 저장합니다.

## 배포

`develop` 브랜치에 푸시하면 [GitHub Actions](.github/workflows/deploy-api.yml)가 서버에 접속해 이미지를 새로 빌드하고 컨테이너를 교체합니다. 배포에서는 `.env` 대신 저장소의 Actions Secrets와 Variables를 사용합니다.

- Secrets: `SERVER_HOST`, `SERVER_USERNAME`, `SERVER_KEY`, `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, `ELEVENLABS_API_KEY`
- Variables: `APP_DIR`, `TARGET_BRANCH`, `REPO_URL`, `CONTAINER_NAME`, `IMAGE_NAME`, `CONTEXT_DIR`, `DEEPGRAM_MODEL`, `DEEPGRAM_LANGUAGE`, `DEEPGRAM_ENDPOINTING_MS`, `ELEVENLABS_TTS_MODEL_ID`, `ELEVENLABS_BASE_URL`

여기에 없는 환경변수는 배포에 전달되지 않아 기본값으로 동작합니다.

새 이미지를 먼저 빌드하고 성공했을 때만 컨테이너를 교체하므로, 서비스가 멈추는 시간은 새 컨테이너가 뜨는 동안뿐입니다. 새 컨테이너가 2분 안에 헬스체크를 통과하지 못하면 이전 컨테이너로 되돌리고 배포를 실패로 끝냅니다. 직전 이미지는 `<IMAGE_NAME>:previous`로 하나만 남깁니다. `APP_DIR`은 배포할 때마다 지우고 다시 받는 폴더이므로 배포 전용으로 지정해야 합니다.

서버 구축 문서: [AWS Lightsail](service-setting/01_aws-lightsail.md), [Docker](service-setting/02_docker.md), [Nginx Proxy Manager](service-setting/03_nginx-proxy-manager.md)

## 라이브러리

| 구분 | 이름 | 버전 |
| --- | --- | --- |
| 언어 | Python | 3.14 |
| 웹 서버 | FastAPI / Uvicorn | 0.170.1 / 0.58.0 |
| 데이터 검증, 설정 | Pydantic / pydantic-settings | 2.14.4 / 2.16.4 |
| 통신 | websockets / HTTPX | 17.4 / 0.29.0 |
| AI SDK | openai / elevenlabs | 3.76.1 / 2.86.0 |
| 띄어쓰기 보정 | PyKoSpacing / TensorFlow | 0.5 / 2.22.1 |

직접 쓰는 라이브러리는 `requirements.in`에 적고, `requirements.txt`는 그 파일로 생성합니다. 생성 명령은 `requirements.in` 첫머리에 있습니다. setuptools는 PyKoSpacing이 사용하는 `pkg_resources` 때문에 81 버전에 묶여 있습니다.

## 역할 분담

커밋 이력을 기준으로 정리했습니다.

| 이름 | 담당 |
| --- | --- |
| 한재용 ([rigizer](https://github.com/rigizer)) | 저장소 생성, PR 병합, 1:1 통화용 WebRTC 시그널링과 TURN 서버(`feature/virtual-phonecall` 브랜치) |
| 윤수용 ([Richardyun01](https://github.com/Richardyun01)) | 서버 초기 구성과 배포 자동화, 실시간 음성 인식, 음성 클론과 합성, 답변 추천 스트리밍 |
| 윤혜린 ([YOOhyerin](https://github.com/YOOhyerin)) | 답변 추천, 발화 교정, 침묵 감지, 이해 실패 감지 |

## 라이선스

[GPL-3.0](LICENSE)
