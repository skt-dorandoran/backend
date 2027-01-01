from pydantic import BaseModel, Field


class TokenResponse(BaseModel):
    accessToken: str = Field(description="`Authorization: Bearer <accessToken>`으로 보낼 토큰")
    tokenType: str = Field(default="Bearer", description="항상 `Bearer`")
    expiresIn: int = Field(description="유효 기간 (초). 90일", examples=[7776000])
