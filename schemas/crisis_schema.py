from pydantic import BaseModel, Field
from typing import Literal


class ComprehensionCheckRequest(BaseModel):
    callId: str = Field(..., description="통화 고유 ID")
    text: str = Field(..., description="STT로 변환된 텍스트")
    timestamp: str = Field(..., description="STT 결과 생성 시각 (ISO 8601)")
    isFinal: bool = Field(default=True, description="최종 결과 여부")


class ComprehensionCheckResponse(BaseModel):
    status: Literal["ok", "monitoring", "alert", "error"] = Field(
        description="`ok`: 새로 감지한 표현 없음, `monitoring`: 감지했지만 기준 미만, `alert`: 기준 도달"
    )
    callId: str = Field(description="통화 ID")
    keywordMatched: bool = Field(description="이해 실패 표현이 있는지 여부")
    matchedKeywords: list[str] | None = Field(default=None, description="감지한 표현")
    duplicateDetected: bool | None = Field(default=None, description="10초 안에 같은 표현이 반복되어 세지 않았으면 `true`")
    failureCount: int = Field(description="지금까지 센 횟수. 기준에 도달하거나 2분 동안 말이 없으면 0부터 다시 셉니다.")
    threshold: int = Field(description="기준 횟수")
    enableAiCorrection: bool | None = Field(default=None, description="기준에 도달해 AI 교정으로 바꿔야 하면 `true`")
    timestamp: str = Field(description="판정 시각 (ISO 8601, KST)")


class ComprehensionCheckErrorResponse(BaseModel):
    status: Literal["error"]
    code: str
    message: str
