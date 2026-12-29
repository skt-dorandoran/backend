from pydantic import BaseModel, Field
from typing import Literal, Any


class TranscribeDoneResponse(BaseModel):
    transcribedText: str
    confidence: float = Field(ge=0.0, le=1.0)
    duration: int  # ms (가능하면 측정/추정)
    processingTime: int  # ms
    message: str
    timestamp: str  # ISO 8601 (UTC)


class StreamEvent(BaseModel):
    """
    SSE/WS로 보내는 이벤트(권장 포맷)
    """
    type: Literal["interim", "final", "meta", "error", "done", "silence_detected"]
    text: str | None = None
    confidence: float | None = None
    is_final: bool | None = None
    raw: dict[str, Any] | None = None
