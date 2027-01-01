from typing import Literal

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """공통 오류 형식 (422 제외)"""

    detail: str = Field(description="사용자에게 보여 줄 수 있는 오류 설명")


class AIErrorResponse(ErrorResponse):
    """외부 AI 서비스를 쓸 수 없을 때의 형식"""

    code: Literal["ai_quota_exceeded", "ai_rate_limited", "ai_unavailable"] = Field(
        description="`ai_quota_exceeded`: 사용량을 다 씀, `ai_rate_limited`: 잠시 호출이 몰림, `ai_unavailable`: 그 밖의 이유"
    )


class UpstreamErrorDetail(BaseModel):
    message: str = Field(description="오류 설명")
    status_code: int = Field(description="외부 서비스가 반환한 상태 코드")


class UpstreamErrorResponse(BaseModel):
    """음성 삭제를 ElevenLabs가 거부했을 때의 형식"""

    detail: UpstreamErrorDetail
