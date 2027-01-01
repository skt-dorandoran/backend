import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from collections.abc import AsyncIterator

from core import api_docs
from schemas.ai_schema import (
    GenerateResponseRequest,
    GenerateResponseResponse,
    CorrectSpeechRequest,
    CorrectSpeechResponse,
)
from services.ai_provider import AIError
from services.ai_service import AIService

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
ai_service = AIService()
logger = logging.getLogger(__name__)


def _internal_error(name: str, e: Exception) -> HTTPException:
    """예외 메시지에는 통화 내용이나 키 정보가 섞일 수 있어 종류와 상태 코드만 기록한다."""
    logger.error("%s failed: %s status=%s", name, type(e).__name__, getattr(e, "status_code", None))
    return HTTPException(status_code=500, detail="AI 응답 생성 중 오류가 발생했습니다")


AI_ERROR_MESSAGES = {
    "ai_quota_exceeded": "AI 사용량을 모두 썼습니다",
    "ai_rate_limited": "AI 요청이 몰리고 있습니다. 잠시 후 다시 시도해 주세요",
    "ai_unavailable": "지금은 AI 기능을 쓸 수 없습니다",
}


def _ai_unavailable(e: AIError) -> JSONResponse:
    """이 서버의 호출 횟수 제한(429)과 구분되도록 503으로 알린다. 원인은 ai_provider가 기록한다."""
    return JSONResponse(
        {"detail": AI_ERROR_MESSAGES[e.code], "code": e.code},
        status_code=503,
        headers={"Retry-After": str(e.retry_after_seconds)},
    )


@router.post(
    "/generate-response-static",
    response_model=GenerateResponseResponse,
    operation_id="generateResponseStatic",
    summary="답변 추천 (한 번에 응답)",
    response_description="추천 답변",
    responses={
        400: api_docs.error(api_docs.BODY_UNREADABLE, "There was an error parsing the body"),
        413: api_docs.error(api_docs.TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        500: api_docs.error("AI 결과의 형식이 올바르지 않음", "AI 응답 생성 중 오류가 발생했습니다"),
        503: api_docs.ai_unavailable(),
        **api_docs.auth_errors(),
    },
)
async def generate_response_static(request: GenerateResponseRequest):
    """상대방의 말과 대화 맥락에 맞는 답변 2개를 만들어 한 번에 반환합니다."""
    try:
        return await ai_service.generate_response(request)
    except AIError as e:
        return _ai_unavailable(e)
    except Exception as e:
        raise _internal_error("generate-response-static", e)


@router.post(
    "/generate-response",
    response_model=GenerateResponseResponse,
    operation_id="generateResponse",
    summary="답변 추천 (나눠서 전송)",
    response_description="추천 답변. JSON 하나를 여러 조각으로 나눠 보냄",
    responses={
        400: api_docs.error(api_docs.BODY_UNREADABLE, "There was an error parsing the body"),
        413: api_docs.error(api_docs.TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        500: api_docs.error("응답을 시작하지 못함", "AI 응답 생성 중 오류가 발생했습니다"),
        503: api_docs.ai_unavailable(),
        **api_docs.auth_errors(),
    },
)
async def generate_response(request: GenerateResponseRequest):
    """
    상대방의 말과 대화 맥락에 맞는 답변 2개를 만들면서 바로 보냅니다.

    응답은 JSON 하나를 여러 조각으로 나눠 보내는 형태(chunked)이며, SSE가 아닙니다. 모두 받으면
    `generate-response-static`과 같은 형식입니다. 앱은 다 받기 전에도 `responses`의 `text`를 읽어 화면에 표시합니다.

    `responses`는 AI 출력을 검사하지 않고 그대로 전달합니다. 전송 중에 오류가 나면 상태 코드는 200인 채로
    연결이 끊기므로, 끝까지 받지 못한 응답은 실패로 처리해야 합니다.
    """
    stream = ai_service.generate_response_stream(request)
    try:
        # 첫 조각은 AI가 첫 글자를 보낸 뒤 나온다. 여기서 받아 두어야 그 전의 실패를 상태 코드로 알릴 수 있다.
        first = await anext(stream)
    except AIError as e:
        return _ai_unavailable(e)
    except Exception as e:
        raise _internal_error("generate-response", e)

    async def body() -> AsyncIterator[bytes]:
        yield first
        async for chunk in stream:
            yield chunk

    return StreamingResponse(
        body(),
        media_type="application/json",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/correct-speech",
    response_model=CorrectSpeechResponse,
    operation_id="correctSpeech",
    summary="발화 교정",
    response_description="교정 결과",
    responses={
        400: api_docs.error(api_docs.BODY_UNREADABLE, "There was an error parsing the body"),
        413: api_docs.error(api_docs.TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        500: api_docs.error("AI 결과의 형식이 올바르지 않음", "AI 응답 생성 중 오류가 발생했습니다"),
        503: api_docs.ai_unavailable(),
        **api_docs.auth_errors(),
    },
)
async def correct_speech(request: CorrectSpeechRequest):
    """발음이 부정확해 잘못 인식된 문장을 대화 맥락에 맞는 문장으로 고칩니다."""
    try:
        return await ai_service.correct_speech(request)
    except AIError as e:
        return _ai_unavailable(e)
    except Exception as e:
        raise _internal_error("correct-speech", e)
