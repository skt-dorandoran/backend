import logging
import string
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from typing import Literal
from collections.abc import AsyncIterator

from core.auth import get_device_id
from core.settings import settings
from schemas.ai_schema import (
    GenerateResponseRequest,
    GenerateResponseResponse,
    CorrectSpeechRequest,
    CorrectSpeechResponse,
)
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


@router.post("/generate-response-static", response_model=GenerateResponseResponse)
async def generate_response_static(request: GenerateResponseRequest):
    try:
        return await ai_service.generate_response(request)
    except Exception as e:
        raise _internal_error("generate-response-static", e)


@router.post("/generate-response", response_model=GenerateResponseResponse)
async def generate_response(request: GenerateResponseRequest):
    stream = ai_service.generate_response_stream(request)
    try:
        # 첫 조각은 OpenAI 연결 직후 나온다. 여기서 받아 두어야 연결 실패를 500으로 응답할 수 있다.
        first = await anext(stream)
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


@router.post("/correct-speech", response_model=CorrectSpeechResponse)
async def correct_speech(request: CorrectSpeechRequest):
    try:
        return await ai_service.correct_speech(request)
    except Exception as e:
        raise _internal_error("correct-speech", e)

class SynthesizeRequest(BaseModel):
    callId: str
    text: str = Field(min_length=1)
    voiceId: str = Field(..., min_length=1, description="ElevenLabs Voice ID 필수")
    sourceType: Literal["ai_response", "corrected", "typed"]

@router.post("/synthesize-response")
async def synthesize_response(req: SynthesizeRequest, request: Request):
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
