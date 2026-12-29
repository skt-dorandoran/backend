from pydantic import BaseModel, Field
from typing import Literal


class UploadVoiceSampleResponse(BaseModel):
    uploadId: str
    sampleId: str
    sampleName: str
    duration: int = Field(ge=0, description="샘플 길이 (밀리초)")
    uploadedAt: str  # ISO 8601 (UTC, Z)
    nextStep: Literal["train_voice_clone"]
    message: str
    timestamp: str  # ISO 8601 (UTC, Z)


class VoiceCloneResponse(BaseModel):
    voiceId: str = Field(description="만든 음성 모델 ID. 음성 합성과 삭제에 씁니다.", examples=["abcdefghij0123456789"])
    modelName: str = Field(description="요청의 modelName", examples=["내 목소리"])
    fileCount: int = Field(description="사용한 음성 파일 수", examples=[1])


class VoiceDeleteRequest(BaseModel):
    voiceId: str | None = Field(default=None, description="삭제할 음성 모델 ID")


class VoiceDeleteResponse(BaseModel):
    status: str = Field(description="삭제 결과 상태(성공 시 ok)", examples=["ok"])
