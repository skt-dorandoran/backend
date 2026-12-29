import ipaddress

from fastapi import APIRouter, HTTPException, Request, Response

from core.auth import (
    TOKEN_TTL_SECONDS,
    create_access_token,
    docs_auth,
    get_device_id,
    is_valid_access_code,
    new_device_id,
)
from core.rate_limit import RateLimiter
from schemas.auth_schema import RegisterRequest, TokenResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# 접속 코드를 대입해 보는 시도를 막는다. 주소를 바꿔 가며 시도해도 전체 횟수에 걸린다.
register_ip_limiter = RateLimiter(10, 10 * 60)
register_total_limiter = RateLimiter(100, 10 * 60)


def _client_key(request: Request) -> str:
    """요청한 IP. IPv6는 한 사용자가 /64 대역을 통째로 쓰므로 대역으로 묶는다."""
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return host


def _token_response(response: Response, device_id: str) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(accessToken=create_access_token(device_id), expiresIn=TOKEN_TTL_SECONDS)


@router.post("/register", response_model=TokenResponse)
async def register(body: RegisterRequest, request: Request, response: Response):
    """접속 코드를 확인하고 새 기기 ID가 담긴 토큰을 발급한다."""
    retry_after = register_ip_limiter.hit(_client_key(request)) or register_total_limiter.hit("all")
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="등록 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요",
            headers={"Retry-After": str(retry_after)},
        )
    if not is_valid_access_code(body.accessCode):
        raise HTTPException(status_code=401, detail="접속 코드가 올바르지 않습니다")
    return _token_response(response, new_device_id())


@router.post("/refresh", response_model=TokenResponse, dependencies=docs_auth)
async def refresh(request: Request, response: Response):
    """유효한 토큰을 같은 기기 ID의 새 토큰으로 바꾼다."""
    return _token_response(response, get_device_id(request) or new_device_id())
