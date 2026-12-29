import logging

from fastapi import APIRouter, File, Form, Path, Body, UploadFile, HTTPException

from schemas.voice_schema import UploadVoiceSampleResponse, VoiceDeleteRequest, VoiceDeleteResponse
from services.voice_service import VoiceService

from core.settings import settings
from services.clone_service import ElevenLabsService
from starlette.concurrency import run_in_threadpool
from typing import List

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


@router.post("/clone")
async def create_voice_clone(
    modelName: str = Form(..., description="생성할 보이스 이름"),
    modelFile: List[UploadFile] = File(..., description="m4a/wav/mp3 등 음성 샘플 파일들 (여러 개 가능)"),
):
    if not modelFile:
        raise HTTPException(status_code=400, detail="modelFile is required")

    if len(modelFile) > MAX_CLONE_FILES:
        raise HTTPException(status_code=400, detail=f"modelFile은 {MAX_CLONE_FILES}개까지 보낼 수 있습니다")
    if not all(voice_service.is_audio_file(f) for f in modelFile):
        raise HTTPException(status_code=400, detail="modelFile은 음성 파일이어야 합니다")

    # 파일 바이트 읽기
    file_bytes_list: List[bytes] = []
    for f in modelFile:
        data = await f.read()
        if not data:
            raise HTTPException(status_code=400, detail=f"Empty file: {f.filename}")
        file_bytes_list.append(data)

    try:
        # SDK가 동기 방식이라 이벤트 루프(실시간 STT 등)를 막지 않도록 스레드에서 실행한다.
        voice_id = await run_in_threadpool(
            _service.create_voice_clone, name=modelName, file_bytes_list=file_bytes_list
        )
        return {
            "voiceId": voice_id,
            "modelName": modelName,
            "fileCount": len(modelFile),
        }
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{voiceId}", response_model=VoiceDeleteResponse)
async def delete_voice(
    voiceId: str = Path(..., description="삭제할 음성 모델 ID"),
):
    """
    ElevenLabs 음성 모델 삭제
    
    - **voiceId**: 삭제할 음성 ID
    
    DELETE /api/v1/voice/{voiceId}
    """
    try:
        result = await voice_service.delete_voice(voiceId)
        status = result.get("status", "ok")
        return VoiceDeleteResponse(status=status)
    
    except HTTPException:
        # voice_service에서 발생한 HTTPException은 그대로 전달
        raise
    
    except Exception as e:
        logger.error("delete_voice failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="음성 모델 삭제 중 오류가 발생했습니다")
