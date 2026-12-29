from fastapi import APIRouter, UploadFile, File, Query, WebSocket
from fastapi.responses import StreamingResponse

from core import api_docs
from core.auth import docs_auth
from services.stt_service import transcribe_file_sse, stream_transcribe_ws

router = APIRouter(prefix="/api/v1/speech", tags=["speech"])


SSE_EXAMPLE = """event: meta
data: {"type": "meta", "text": null, "confidence": null, "is_final": null, "raw": {"message": "stream_start"}}

event: final
data: {"type": "final", "text": "안녕하세요", "confidence": 0.97, "is_final": true, "raw": {}}

event: done
data: {"type": "done", "text": null, "confidence": null, "is_final": null, "raw": {"transcribedText": "안녕하세요", "confidence": 0.97, "duration": 0, "processingTime": 2150, "message": "음성이 성공적으로 텍스트로 변환되었습니다", "timestamp": "2026-01-01T12:00:00+09:00"}}

"""


@router.post(
    "/transcribe",
    dependencies=docs_auth,
    operation_id="transcribeFile",
    summary="음성 파일 인식 (개발용)",
    response_class=StreamingResponse,
    response_description="인식 결과 이벤트 스트림",
    responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}, "example": SSE_EXAMPLE}}},
        400: api_docs.error(api_docs.BODY_UNREADABLE, "There was an error parsing the body"),
        413: api_docs.error(api_docs.UPLOAD_TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        **api_docs.auth_errors(),
    },
)
async def transcribe(
    file: UploadFile = File(..., description="음성 파일 (wav, mp3, m4a 등)"),
    language: str | None = Query(default=None, description="인식할 언어. 생략하면 서버 설정(`ko`)", examples=["ko"]),
    model: str | None = Query(default=None, description="Deepgram 모델. 생략하면 서버 설정(`nova-3`)", examples=["nova-3"]),
):
    """
    업로드한 음성 파일을 인식해 결과를 SSE(`text/event-stream`)로 바로 보냅니다. 앱은 쓰지 않는 개발용 API입니다.

    이벤트 이름은 `data`의 `type`과 같고, `data`는 `type`, `text`, `confidence`, `is_final`, `raw`를 담은 JSON입니다.

    | 이벤트 | 내용 |
    | --- | --- |
    | `meta` | 시작 알림 |
    | `interim` | 인식 중인 문장. `raw`는 Deepgram 원본 |
    | `final` | 확정된 문장. `raw`는 Deepgram 원본 |
    | `done` | 전체 결과. `raw`에 `transcribedText`, `confidence`, `processingTime`(ms) 등이 있고 `duration`은 항상 0 |
    | `error` | 오류. `text`에 설명이 있으며 이 뒤로는 이벤트가 없음 |

    응답이 시작된 뒤에 난 오류는 상태 코드가 200인 채로 `error` 이벤트로 전달됩니다.
    """
    return await transcribe_file_sse(file, language=language, model=model)


@router.websocket("/transcribe/ws")
async def transcribe_ws(
    websocket: WebSocket,
    encoding: str = Query(default="linear16"),
    sample_rate: int = Query(default=16000),
    channels: int = Query(default=1),
    language: str | None = Query(default=None),
    model: str | None = Query(default=None),
):
    """
    실시간 스트리밍: 클라이언트가 binary frame으로 오디오를 보내면
    transcript를 즉시 WS로 push
    """
    # print("WS route hit")
    await stream_transcribe_ws(
        websocket,
        encoding=encoding,
        sample_rate=sample_rate,
        channels=channels,
        language=language,
        model=model,
    )


# =============================
# Local Test Functions
# =============================

# from services.stt_service import transcribe_file_batch

# @router.post("/transcribe/local")
# async def transcribe(
#     file: UploadFile = File(...),
#     language: str | None = Query(default=None),
#     model: str | None = Query(default=None),
# ):
#     return await transcribe_file_batch(file, language=language, model=model)