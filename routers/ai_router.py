import logging
import string
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from typing import Literal
from collections.abc import AsyncIterator

from core import api_docs
from core.auth import get_device_id
from core.settings import settings
from schemas.ai_schema import (
    GenerateResponseRequest,
    GenerateResponseResponse,
    CorrectSpeechRequest,
    CorrectSpeechResponse,
)
from services.ai_provider import AIError
from services.ai_service import AIService
from services.tts_service import ElevenTTSError, ElevenTTSService, ElevenVoiceNotFoundError
from services.voice_ownership import VoiceLookupError, VoiceNotFoundError, voice_ownership

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
ai_service = AIService()
logger = logging.getLogger(__name__)

tts_service = ElevenTTSService(
    api_key=settings.ELEVENLABS_API_KEY,
    model_id=settings.ELEVENLABS_TTS_MODEL_ID,
    base_url=settings.ELEVENLABS_BASE_URL,
)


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

class SynthesizeRequest(BaseModel):
    callId: str = Field(description="통화를 구분하는 ID. 응답의 `X-Call-Id` 헤더에 담깁니다.", examples=["call_1"])
    text: str = Field(min_length=1, description="읽을 문장. 공백만 있으면 400", examples=["예약 시간을 확인하고 싶어요."])
    voiceId: str = Field(..., min_length=1, description="음성 클론으로 만든 모델 ID (영문과 숫자 10~64자)", examples=["abcdefghij0123456789"])
    sourceType: Literal["ai_response", "corrected", "typed"] = Field(
        description="문장의 출처. `ai_response`: 추천 답변, `corrected`: 교정한 발화, `typed`: 직접 입력. 결과에는 영향이 없습니다."
    )

def _header(description: str, type_: str = "integer") -> dict:
    return {"description": description, "schema": {"type": type_}}


@router.post(
    "/synthesize-response",
    operation_id="synthesizeSpeech",
    summary="음성 합성",
    response_class=Response,
    response_description="16bit 모노 16kHz WAV 파일",
    responses={
        200: {
            "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
            "headers": {
                "Content-Disposition": _header('`attachment; filename="response_audio.wav"`', "string"),
                "X-Call-Id": _header("요청의 callId. 한글처럼 헤더에 넣을 수 없는 문자는 퍼센트 인코딩", "string"),
                "X-Duration": _header("음성 길이 (ms)"),
                "X-Sample-Rate": _header("샘플레이트 (Hz)"),
                "X-Processing-Time": _header("전체 처리 시간 (ms)"),
                "X-Model-Load-Time": _header("X-TTS-Time과 같은 값 (ms)"),
                "X-TTS-Time": _header("음성 합성 시간 (ms)"),
            },
        },
        400: api_docs.error("voiceId 형식이 올바르지 않음, text가 공백뿐임, 본문을 읽을 수 없음, ElevenLabs가 합성을 거부함", "음성 합성에 실패했습니다"),
        403: api_docs.error("다른 기기가 만들었거나 소유자를 알 수 없는 모델", "이 음성 모델을 사용할 권한이 없습니다"),
        404: api_docs.error("없는 모델", "음성 클론 모델을 찾을 수 없습니다"),
        413: api_docs.error(api_docs.TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        500: api_docs.error("ElevenLabs에 연결하지 못함", "음성 합성 중 오류가 발생했습니다"),
        502: api_docs.error("모델의 소유자를 확인하지 못함", "음성 모델 정보를 확인하지 못했습니다"),
        **api_docs.auth_errors(),
    },
)
async def synthesize_response(req: SynthesizeRequest, request: Request):
    """클론한 목소리로 문장을 읽은 WAV 파일을 반환합니다. 이 기기로 만든 음성 모델만 쓸 수 있습니다."""
    # print(f"DEBUG: voiceId received: '{req.voiceId}'")

    if not req.text.strip():
        raise HTTPException(status_code=400, detail="텍스트 필드는 필수입니다")

    try:
        await voice_ownership.require_owner(req.voiceId.strip(), get_device_id(request))
        wav_bytes, m = await tts_service.synthesize_wav_with_metrics(
            voice_id=req.voiceId,
            text=req.text,
        )
    except HTTPException:
        raise
    except VoiceNotFoundError:
        raise HTTPException(status_code=404, detail="음성 클론 모델을 찾을 수 없습니다")
    except VoiceLookupError:
        raise HTTPException(status_code=502, detail="음성 모델 정보를 확인하지 못했습니다")
    except ElevenVoiceNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ElevenTTSError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("synthesize-response failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="음성 합성 중 오류가 발생했습니다")

    headers = {
        "Content-Disposition": 'attachment; filename="response_audio.wav"',
        # 헤더에 넣을 수 없는 문자(한글, 줄바꿈 등)는 퍼센트 인코딩한다.
        "X-Call-Id": quote(req.callId, safe=string.punctuation + " "),
        "X-Duration": str(m["duration_ms"]),
        "X-Sample-Rate": str(m["sample_rate"]),
        "X-Processing-Time": str(m["processing_ms"]),
        "X-Model-Load-Time": str(m["model_load_ms"]),
        "X-TTS-Time": str(m["tts_ms"]),
    }

    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers=headers,
    )
