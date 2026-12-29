from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    accessCode: str = Field(min_length=1, max_length=200, description="운영자에게 받은 접속 코드")


class TokenResponse(BaseModel):
    accessToken: str
    tokenType: str = "Bearer"
    expiresIn: int = Field(description="유효 기간 (초)")
