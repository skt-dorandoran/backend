# 로컬 테스트

## 유의사항
- 모든 명령어 기반 실행은 최상위 폴더에서 수행합니다.
- 로컬 환경변수(.env)는 최상위 폴더에 위치하면 됩니다.
- 환경변수 항목은 [README](../README.md#환경변수)를 참고합니다.

## 인증
백엔드 서버를 거치는 테스트에는 토큰이 필요합니다. 서버를 띄운 뒤 `.env`의 `AUTH_ACCESS_CODES`에 적은 접속 코드로 토큰을 받아 환경변수에 넣습니다. 스크립트가 이 값을 읽어 요청에 붙입니다.
```bash
read -rs ACCESS_CODE   # 접속 코드 입력
export API_ACCESS_TOKEN=$(curl -s http://127.0.0.1:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' -d "{\"accessCode\":\"$ACCESS_CODE\"}" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["accessToken"])')
```
`index-2.html`을 인증 없이 쓸 때는 `.env`에 `AUTH_ENABLED=false`를 적습니다. 로컬 환경에서만 끌 수 있습니다.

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