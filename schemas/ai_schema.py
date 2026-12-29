from pydantic import BaseModel, Field
from typing import Literal

_CALL_ID = "통화를 구분하는 ID. 응답에 그대로 담깁니다."
_PHONE_NUMBER = "상대방 전화번호. 현재 처리에 쓰지 않습니다."


class ConversationMessage(BaseModel):
    role: Literal["other", "user"] = Field(description="`other`: 상대방, `user`: 앱 사용자")
    text: str = Field(description="말한 내용", examples=["여보세요, 도란의원입니다."])


class GenerateResponseRequest(BaseModel):
    callId: str = Field(description=_CALL_ID, examples=["call_1"])
    userSpeech: str = Field(..., description="상대방의 발화", examples=["무엇을 도와드릴까요?"])
    conversationHistory: list[ConversationMessage] = Field(
        default_factory=list, description="최근 대화. 오래된 것부터 넣습니다."
    )
    phoneNumber: str | None = Field(default=None, description=_PHONE_NUMBER)


class ResponseItem(BaseModel):
    id: str = Field(examples=["response_1"])
    text: str = Field(description="추천 답변", examples=["예약 시간을 확인하고 싶어요."])
    tone: Literal["friendly", "formal", "casual", "professional", "polite"] = Field(description="말투")
    priority: int = Field(ge=1, le=3, description="표시 순서")


class GenerateResponseResponse(BaseModel):
    callId: str = Field(description="요청의 callId", examples=["call_1"])
    responses: list[ResponseItem] = Field(description="추천 답변 (2개를 요청함)")
    generatedAt: str = Field(description="생성 시각 (ISO 8601, KST)", examples=["2026-01-01T12:00:00+09:00"])
    processingTime: float = Field(description="처리 시간 (초)", examples=[1.234])


class CorrectSpeechRequest(BaseModel):
    callId: str = Field(..., min_length=1, description=_CALL_ID, examples=["call_1"])
    rawText: str = Field(..., min_length=1, description="음성 인식 결과 (잘못 인식된 문장)", examples=["안녀하세오 예양 하려고요"])
    conversationHistory: list[ConversationMessage] = Field(default_factory=list, description="최근 3~5턴 대화 맥락")
    phoneNumber: str | None = Field(default=None, description=_PHONE_NUMBER)


class CorrectSpeechResponse(BaseModel):
    callId: str = Field(description="요청의 callId", examples=["call_1"])
    correctedText: str = Field(description="AI가 교정한 텍스트", examples=["안녕하세요, 예약하려고요."])
    rawText: str = Field(description="입력 원본 (디버깅용)", examples=["안녀하세오 예양 하려고요"])
    confidence: float = Field(ge=0.0, le=1.0, description="교정 신뢰도", examples=[0.85])
    processingTime: int = Field(description="처리 시간 (ms)", examples=[850])
    message: str = Field(examples=["발화 교정이 완료되었습니다"])
    timestamp: str = Field(description="ISO 8601 KST", examples=["2026-01-01T12:00:00+09:00"])
