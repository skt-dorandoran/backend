"""서버가 제공하지 않는 음성 API의 주소.

이 주소를 부르는 앱이 기다리거나 다시 시도하지 않고 바로 실패로 처리하도록 정해진 응답을 준다.
토큰은 AuthMiddleware가 먼저 확인한다. 본문과 음성은 읽지 않으므로 함수에 매개변수를 추가하지 않는다.
"""

from fastapi import APIRouter, WebSocket, status
from fastapi.responses import JSONResponse

CODE = "not_provided"

router = APIRouter(prefix="/api/v1", include_in_schema=False)


@router.post("/speech/transcribe")
@router.post("/voice/clone")
@router.delete("/voice/{voiceId}")
@router.post("/ai/synthesize-response")
async def not_provided():
    return JSONResponse({"detail": "서버에서 제공하지 않는 기능입니다", "code": CODE}, status_code=status.HTTP_410_GONE)


@router.websocket("/speech/transcribe/ws")
async def not_provided_ws(websocket: WebSocket):
    # 앱은 1008로 닫히면 다시 연결하지 않는다.
    await websocket.accept()
    await websocket.close(status.WS_1008_POLICY_VIOLATION, CODE)
