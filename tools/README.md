# 로컬 테스트

## 유의사항
- 모든 명령어 기반 실행은 최상위 폴더에서 수행합니다.
- 로컬 환경변수(.env)는 최상위 폴더에 위치하면 됩니다.
- 환경변수 항목은 [README](../README.md#환경변수)를 참고합니다.
- 마이크, 스피커를 쓰는 스크립트에는 추가 라이브러리가 필요합니다. PyAudio를 빌드하려면 PortAudio를 먼저 설치합니다. (macOS: `brew install portaudio`, Ubuntu: `sudo apt install portaudio19-dev`)
    ```
    pip install -r requirements-tools.txt
    ```

## 인증
백엔드 서버를 거치는 테스트에는 토큰이 필요합니다. 서버를 띄운 뒤 `.env`의 `AUTH_ACCESS_CODES`에 적은 접속 코드로 토큰을 받아 환경변수에 넣습니다. 스크립트가 이 값을 읽어 요청에 붙입니다.
```bash
read -rs ACCESS_CODE   # 접속 코드 입력
export API_ACCESS_TOKEN=$(curl -s http://127.0.0.1:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' -d "{\"accessCode\":\"$ACCESS_CODE\"}" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["accessToken"])')
```
음성 모델은 만든 토큰으로만 쓸 수 있습니다. TTS 테스트에 쓸 모델도 같은 토큰으로 만듭니다.
```bash
curl http://127.0.0.1:8000/api/v1/voice/clone -H "Authorization: Bearer $API_ACCESS_TOKEN" \
  -F modelName=test -F modelFile=@sample.wav
```
다른 음성 모델로 테스트하거나 `index.html`을 쓸 때는 `.env`에 `AUTH_ENABLED=false`를 적어 인증을 끕니다. 로컬 환경에서만 끌 수 있습니다.

## STT 테스트
### test_deepgram_local_latency.py
테스트 1단계, 로컬 파일을 입력받아 속도를 측정합니다.

- 기본 실행
    ```
    python tools/test_deepgram_local_latency.py --wav tools/wav_test.wav
    ```

- 파라미터 포함 실행
    ```
    python tools/test_deepgram_local_latency.py \
    --wav tools/wav_test.wav \              // 테스트 음성 파일명(항상 wav)
    --model nova-3 \                        // Deepgram 모델 (기본 nova-3)
    --language ko \                         // 인식 언어 (기본 한국어)
    --chunk-ms 50 \                         // 청크 입력 속도 (기본 75)
    --realtime \                            // 실시간성 플래그
    --endpointing 250 \                     // 발화가 끝났다고 판단하는 시간
    --no-interim \                          // 중간 과정 출력 플래그
    --no-punctuate \                        // 문장부호 자동 보정 플래그
    --no-smart-format \                     // 자연스러운 포맷팅 플래그 
    --final-wait-sec 3 \                    // 마지막 final 결과가 도착할 시간을 추가로 기다리는 시간
    --verbose \                             // 켜면 수신되는 텍스트를 즉시 출력 플래그
    ```

### test_mic_realtime.py
테스트 2단계, 로컬에서 사용자가 마이크로 음성을 입력하여 출력을 확인합니다.
```
python -m tools.test_mic_realtime
```

### test_ws_silence_detection.py
테스트 3단계, 백엔드 WebSocket STT API + 침묵 감지 기능을 테스트합니다.

**사전 준비**: 백엔드 서버가 실행 중이어야 합니다.
```bash
# 터미널 1: 서버 실행
python -m uvicorn main:app --reload
```

- 기본 실행 (침묵 감지 활성화: 3초)
    ```bash
    # 터미널 2: 테스트 실행
    python tools/test_ws_silence_detection.py
    ```

- 설정 변경: 파일 내부 `SILENCE_THRESHOLD` 값 수정
    ```python
    # 침묵 감지 활성화 (3~N초)
    SILENCE_THRESHOLD = 3.0  # 3초간 침묵 시 알림

    # 침묵 감지 비활성화
    SILENCE_THRESHOLD = None  # 침묵 감지 기능 꺼짐
    ```

- 테스트 시나리오
    1. 마이크로 말하기 → STT 결과 확인
    2. 3초간 침묵 유지 → `silence_detected` 이벤트 확인
    3. 다시 말하기 → 타이머 리셋 확인

**주의사항**:
- `test_mic_realtime.py`는 Deepgram API에 **직접 연결** (서버 불필요)
- `test_ws_silence_detection.py`는 **백엔드 서버 경유** (서버 필수)

### index.html
테스트 4단계, 간이적인 프론트엔드-웹소켓 연결로 로컬에서 사용자가 마이크로 음성을 입력하여 출력을 확인합니다. 브라우저의 WebSocket은 인증 헤더를 보낼 수 없어 [인증을 끈 서버](#인증)에서만 동작합니다.

로컬 프론트엔드의 실행을 위해 main.py에서 기존의 @app.get("/") 부분을 주석 처리하고
```
@app.get("/")
def main():
    return "Goodbye Everyone, Hello SKT FLY AI!"
```

파일 하단 아래 @app.get("/") 부분의 주석을 해제한 뒤 로컬에서 접속하면 됩니다.
```
from fastapi.responses import FileResponse

@app.get("/")
async def get_test_page():
    return FileResponse("tools/index.html")
```

## TTS 테스트
아래 테스트는 클론된 Elevenlabs 음성 모델 ID를 요구합니다.

### test_synthesize_wav.py
테스트 1단계, 모델 ID와 문장을 입력받아 wav 파일을 생성합니다.
- 기본 실행
    ```
    python tools/test_synthesize_wav.py --voice-id YOUR_VOICE_ID --play
    ```
- 파라미터 포함 실행
    ```
    python tools/test_synthesize_wav.py \
    --call-id "call_test_001" \             // 음성 세션의 ID 부여
    --voice-id YOUR_VOICE_ID \              // 클론된 음성의 Elevenlabs 호출 ID
    --text "example" \                      // 출력할 텍스트 문장
    --source-type "ai_response" \           // 출력 유형, "ai_response", "corrected", "typed" 중 하나 선택
    --out "response_audio.wav" \            // 출력 저장 파일 명칭 및 형식
    --play                                  // 다운로드 완료 후 자동 재생
    ```

### test_synthesize_pcm_realtime.py
테스트 2단계, 모델 ID와 문장을 입력받아 실시간에 가깝게 출력합니다.
- 기본 실행
    ```
    python tools/test_synthesize_pcm_realtime.py --voice-id YOUR_VOICE_ID
    ```
- 파라미터 포함 실행
    ```
    python tools/test_synthesize_pcm_realtime.py \
    --call-id "call_test_001" \             // 음성 세션의 ID 부여
    --voice-id YOUR_VOICE_ID \              // 클론된 음성의 Elevenlabs 호출 ID
    --text "example" \                      // 출력할 텍스트 문장
    ```

## 스트리밍 테스트
아래 테스트는 OpenAI API를 요구합니다.

### test_openai_model.py
답변 추천, 답변 추천 스트리밍, 발화 교정을 실제 API로 호출해 성공 여부, 응답 형식, 지연, 토큰 사용량을 확인합니다. 서버를 띄울 필요는 없습니다.

`OPENAI_API_KEY`를 환경변수나 `.env`에 넣고 실행합니다. OpenAI가 아닌 서비스는 `OPENAI_BASE_URL`, `OPENAI_MODEL`도 넣습니다. **실제 요금이 발생합니다.** (기본 실행은 6회 호출) 서버 라이브러리를 모두 설치하지 않았다면 아래 두 개만 있어도 됩니다.
```
pip install openai==3.76.1 pydantic-settings==2.16.4
python tools/test_openai_model.py
```
- 파라미터
    - `--model`: 시험할 모델 (기본 `OPENAI_MODEL`의 값)
    - `--count`: 기능별 호출 횟수, 1~5 (기본 2)

### eval_correction.py
발화 교정이 시간, 숫자, 이름, 부정을 함부로 바꾸는지 실제 API로 잽니다. 문장 44개(`correction_cases.json`)는 모두 지어낸 것이라 실제 구음장애 발화의 성능은 아닙니다. **실제 요금이 발생합니다.** (한 번에 66회 호출, 2분 이상)
```
python tools/eval_correction.py --split dev
```
- 파라미터
    - `--split`: `dev`는 지시문을 고칠 때, `test`는 마지막 비교에만 사용
    - `--repeat`: 문장마다 반복할 횟수 (기본 3)
    - `--out`: 결과를 저장할 파일
    - `--rejudge`: 저장한 결과를 호출 없이 다시 판정

### index-2.html
간이적인 프론트엔드로 로컬에서 사용자가 문장을 입력하여 openai의 응답 결과와 응답 시간을 확인합니다. 화면의 accessToken 칸에 [토큰](#인증)을 붙여 넣습니다.

로컬 프론트엔드의 실행을 위해 main.py에서 기존의 @app.get("/") 부분을 주석 처리하고
```
@app.get("/")
def main():
    return "Goodbye Everyone, Hello SKT FLY AI!"
```

파일 하단 아래 @app.get("/") 부분의 주석을 해제한 뒤 로컬에서 접속하면 됩니다.
```
from fastapi.responses import FileResponse

@app.get("/")
async def get_test_page():
    return FileResponse("tools/index-2.html")
```