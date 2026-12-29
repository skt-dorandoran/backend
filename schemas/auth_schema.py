from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    accessCode: str = Field(min_length=1, max_length=200, description="운영자에게 받은 접속 코드", examples=["0123456789ab"])


class TokenResponse(BaseModel):
    accessToken: str = Field(description="`Authorization: Bearer <accessToken>`으로 보낼 토큰")
    tokenType: str = Field(default="Bearer", description="항상 `Bearer`")
    expiresIn: int = Field(description="유효 기간 (초). 90일", examples=[7776000])
