from pydantic import BaseModel, Field


class IceServer(BaseModel):
    urls: list[str] = Field(description="서버 주소", examples=[["turn:turn.example.com:3478?transport=udp"]])
    username: str | None = Field(default=None, description="TURN 계정. STUN에는 없음", examples=["1767225600:0123456789abcdef"])
    credential: str | None = Field(default=None, description="TURN 비밀번호. STUN에는 없음")


class IceServersResponse(BaseModel):
    iceServers: list[IceServer] = Field(description="WebRTC에 넣을 ICE 서버. 서버에 TURN 설정이 없으면 빈 목록")
    expiresIn: int = Field(description="TURN 계정의 유효 기간 (초)", examples=[3600])
