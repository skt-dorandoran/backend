from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """공통 오류 형식 (422 제외)"""

    detail: str = Field(description="사용자에게 보여 줄 수 있는 오류 설명")


class UpstreamErrorDetail(BaseModel):
    message: str = Field(description="오류 설명")
    status_code: int = Field(description="외부 서비스가 반환한 상태 코드")


class UpstreamErrorResponse(BaseModel):
    """음성 삭제를 ElevenLabs가 거부했을 때의 형식"""

    detail: UpstreamErrorDetail
