import logging

from fastapi import APIRouter, File, Form, Path, Request, UploadFile, HTTPException

from schemas.voice_schema import UploadVoiceSampleResponse, VoiceCloneResponse, VoiceDeleteResponse
from schemas.error_schema import ErrorResponse, UpstreamErrorResponse
from services.voice_service import VoiceService

from core import api_docs
from core.auth import get_device_id
from core.settings import settings
from services.clone_service import ElevenLabsService
from services.voice_ownership import VoiceLookupError, VoiceNotFoundError, voice_ownership
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])
voice_service = VoiceService()
logger = logging.getLogger(__name__)

# 클론 요청 하나에 받을 파일 수 상한
MAX_CLONE_FILES = 25


# @router.post("/upload-samples", response_model=UploadVoiceSampleResponse)
# async def upload_voice_samples(
#     sampleName: str = Form(...),
#     audioFile: UploadFile = File(...),
#     audioFormat: str = Form(...),
#     duration: int = Form(...),
#     sampleRate: int = Form(...),
# ):
#     # 명세 준수: multipart/form-data의 Form Fields 그대로 받음
#     # (추가 필드 요구/추가 응답 없음)
#     try:
#         return await voice_service.upload_sample(
#             sample_name=sampleName,
#             audio_file=audioFile,
#             audio_format=audioFormat,
#             duration=duration,
#             sample_rate=sampleRate,
#         )
#     except ValueError as e:
#         raise HTTPException(status_code=400, detail=str(e))


_service = ElevenLabsService(
    api_key=settings.ELEVENLABS_API_KEY,
    base_url=settings.ELEVENLABS_BASE_URL,
)


@router.post(
    "/clone",
    response_model=VoiceCloneResponse,
    operation_id="createVoiceClone",
    summary="음성 클론 생성",
    response_description="음성 모델 생성 성공",
    responses={
        400: api_docs.error("음성 파일이 아니거나 비어 있음, 파일이 25개를 넘음, 본문을 읽을 수 없음, ElevenLabs가 생성을 거부함", "modelFile은 음성 파일이어야 합니다"),
        413: api_docs.error(api_docs.UPLOAD_TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        **api_docs.auth_errors("기기마다 1시간에 20회"),
    },
)
async def create_voice_clone(
    request: Request,
    modelName: str = Form(..., description="생성할 보이스 이름", examples=["내 목소리"]),
    modelFile: list[UploadFile] = File(..., description="m4a/wav/mp3 등 음성 샘플 파일들 (1~25개)"),
):
    """
    음성 샘플로 사용자의 목소리 모델을 만들고 ID를 반환합니다.

    만든 모델은 이 토큰의 기기만 쓰고 지울 수 있습니다. 파일은 저장하지 않고 ElevenLabs로 전달합니다.
    """
    if not modelFile:
        raise HTTPException(status_code=400, detail="modelFile is required")

    if len(modelFile) > MAX_CLONE_FILES:
        raise HTTPException(status_code=400, detail=f"modelFile은 {MAX_CLONE_FILES}개까지 보낼 수 있습니다")
    if not all(voice_service.is_audio_file(f) for f in modelFile):
        raise HTTPException(status_code=400, detail="modelFile은 음성 파일이어야 합니다")

    # 파일 바이트 읽기
    file_bytes_list: list[bytes] = []
    for f in modelFile:
        data = await f.read()
        if not data:
            raise HTTPException(status_code=400, detail=f"Empty file: {f.filename}")
        file_bytes_list.append(data)

    device_id = get_device_id(request)
    try:
        # SDK가 동기 방식이라 이벤트 루프(실시간 STT 등)를 막지 않도록 스레드에서 실행한다.
        voice_id = await run_in_threadpool(
            _service.create_voice_clone,
            name=modelName,
            file_bytes_list=file_bytes_list,
            description=voice_ownership.description_for(device_id) if device_id else None,
        )
        if device_id:
            voice_ownership.remember(voice_id, device_id)
        return {
            "voiceId": voice_id,
            "modelName": modelName,
            "fileCount": len(modelFile),
        }
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/{voiceId}",
    response_model=VoiceDeleteResponse,
    operation_id="deleteVoice",
    summary="음성 모델 삭제",
    response_description="삭제 성공",
    responses={
        400: api_docs.error("voiceId 형식이 올바르지 않음", "voiceId 형식이 올바르지 않습니다"),
        403: api_docs.error("다른 기기가 만들었거나 소유자를 알 수 없는 모델", "이 음성 모델을 사용할 권한이 없습니다"),
        404: api_docs.error("없는 모델", "음성 클론 모델을 찾을 수 없습니다"),
        500: api_docs.error("ElevenLabs에 연결하지 못함", "음성 모델 삭제 중 오류가 발생했습니다"),
        502: api_docs.error(
            "소유자를 확인하지 못했거나 ElevenLabs가 삭제를 거부함. 삭제를 거부한 경우만 `detail`이 객체입니다.",
            "음성 모델 정보를 확인하지 못했습니다",
            model=ErrorResponse | UpstreamErrorResponse,
        ),
        **api_docs.auth_errors(),
    },
)
async def delete_voice(
    request: Request,
    voiceId: str = Path(..., description="삭제할 음성 모델 ID (영문과 숫자 10~64자)", examples=["abcdefghij0123456789"]),
):
    """
    만든 음성 모델을 ElevenLabs에서 삭제합니다. 되돌릴 수 없습니다.

    요청 본문은 필요 없으며 보내도 무시합니다.
    """
    try:
        await voice_ownership.require_owner(voiceId, get_device_id(request))
        result = await voice_service.delete_voice(voiceId)
        voice_ownership.forget(voiceId)
        status = result.get("status", "ok")
        return VoiceDeleteResponse(status=status)
    
    except HTTPException:
        # voice_service에서 발생한 HTTPException은 그대로 전달
        raise

    except VoiceNotFoundError:
        voice_ownership.forget(voiceId)
        raise HTTPException(status_code=404, detail="음성 클론 모델을 찾을 수 없습니다")

    except VoiceLookupError:
        raise HTTPException(status_code=502, detail="음성 모델 정보를 확인하지 못했습니다")
    
    except Exception as e:
        logger.error("delete_voice failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="음성 모델 삭제 중 오류가 발생했습니다")
