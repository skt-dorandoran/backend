"""실시간 음성 인식 WebSocket의 메시지 형식.

services/stt_service.py가 보내는 메시지와 docs/websocket.md가 이 모델과 같은지 tests/test_api_docs.py에서 확인한다.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from schemas.crisis_schema import ComprehensionCheckResponse


class StartMessage(BaseModel):
    """연결한 뒤 처음 보내는 설정"""

    sampleRate: float = Field(gt=0, description="보낼 음성의 샘플레이트 (Hz)")
    callId: str | None = Field(default=None, description="통화 ID. 이해 실패 횟수를 세는 단위이며 생략하면 서버가 만듭니다.")
    silenceThreshold: float | None = Field(
        default=None, ge=3.0, description="침묵으로 볼 시간 (초). 생략하면 침묵을 감지하지 않습니다."
    )


class ControlMessage(BaseModel):
    """음성을 보내는 중에 쓰는 제어 메시지"""

    type: Literal["finalize", "keepalive"] = Field(
        description="`finalize`: 지금까지 보낸 음성을 바로 확정, `keepalive`: 음성 없이 연결 유지"
    )


class _ServerMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InterimMessage(_ServerMessage):
    """인식 중인 문장. 뒤에 오는 메시지로 바뀔 수 있습니다."""

    type: Literal["interim"]
    text: str = Field(description="인식한 문장")
    confidence: float | None = Field(description="신뢰도 (0~1)")
    start: float | None = Field(description="음성에서 문장이 시작한 위치 (초)")
    duration: float | None = Field(description="문장 길이 (초)")
    timestamp: str = Field(description="서버가 보낸 시각 (ISO 8601, KST)")
    processingTime: int = Field(description="연결한 뒤 지난 시간 (ms)")


class FinalMessage(_ServerMessage):
    """확정된 문장. 띄어쓰기를 보정해 보냅니다."""

    type: Literal["final"]
    text: str = Field(description="띄어쓰기를 보정한 문장")
    confidence: float | None = Field(description="신뢰도 (0~1)")
    speech_final: bool = Field(description="말이 끝났다고 판단했는지 여부")
    start: float | None = Field(description="음성에서 문장이 시작한 위치 (초)")
    duration: float | None = Field(description="문장 길이 (초)")
    timestamp: str = Field(description="서버가 보낸 시각 (ISO 8601, KST)")
    processingTime: int = Field(description="연결한 뒤 지난 시간 (ms)")


class ComprehensionCheckMessage(ComprehensionCheckResponse):
    """이해 실패 감지 결과. `final`마다 이어서 보냅니다."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["comprehension_check"]


class SilenceDetectedMessage(_ServerMessage):
    """침묵 감지. 다시 말할 때까지 한 번만 보냅니다."""

    type: Literal["silence_detected"]
    silenceDuration: float = Field(description="말이 없었던 시간 (초)")
    timestamp: str = Field(description="서버가 보낸 시각 (ISO 8601, KST)")


class ErrorMessage(_ServerMessage):
    """오류. 보낸 뒤 연결을 끝냅니다. `text` 외의 필드는 서버에 음성 인식 키가 없을 때만 `null`로 들어갑니다."""

    type: Literal["error"]
    text: str = Field(description="오류 설명")
    confidence: None = None
    is_final: None = None
    raw: None = None


ServerMessage = Annotated[
    InterimMessage | FinalMessage | ComprehensionCheckMessage | SilenceDetectedMessage | ErrorMessage,
    Field(discriminator="type"),
]
