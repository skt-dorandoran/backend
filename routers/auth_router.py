import ipaddress

from fastapi import APIRouter, HTTPException, Request, Response

from core import api_docs
from core.auth import (
    TOKEN_TTL_SECONDS,
    create_access_token,
    docs_auth,
    get_device_id,
    new_device_id,
)
from core.client_ip import get_client_ip
from core.rate_limit import RateLimiter
from schemas.auth_schema import TokenResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# 등록을 되풀이해 기기별 호출 제한을 피하지 못하게 한다. 주소를 바꿔 가며 등록해도 전체 횟수에 걸린다.
register_ip_limiter = RateLimiter(10, 10 * 60)
register_total_limiter = RateLimiter(100, 10 * 60)


async def _client_key(request: Request) -> str:
    """요청한 IP. IPv6는 한 사용자가 /64 대역을 통째로 쓰므로 대역으로 묶는다."""
    host = await get_client_ip(request)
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


@router.post(
    "/register",
    response_model=TokenResponse,
    operation_id="registerDevice",
    summary="기기 등록과 토큰 발급",
    response_description="토큰 발급 성공",
    openapi_extra=api_docs.NO_AUTH,
    responses={
        413: api_docs.error(api_docs.TOO_LARGE, "요청 크기가 허용 범위를 넘었습니다"),
        429: api_docs.rate_limited("IP마다 10분에 10회, 전체 10분에 100회"),
    },
)
async def register(request: Request, response: Response):
    """
    새 기기로 등록하고 토큰을 발급합니다. 본문은 필요 없으며 보내도 읽지 않습니다.

    호출할 때마다 새 기기로 등록되므로 앱은 처음 켤 때 한 번만 부르고, 받은 토큰을 저장해 두었다가
    만료되기 전에 갱신 API를 써야 합니다.
    """
    retry_after = register_ip_limiter.hit(await _client_key(request)) or register_total_limiter.hit("all")
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="등록 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요",
            headers={"Retry-After": str(retry_after)},
        )
    return _token_response(response, new_device_id())


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=docs_auth,
    operation_id="refreshToken",
    summary="토큰 갱신",
    response_description="새 토큰 발급 성공",
    responses=api_docs.auth_errors(),
)
async def refresh(request: Request, response: Response):
    """
    유효한 토큰을 같은 기기의 새 토큰으로 바꿉니다. 본문은 없습니다.

    유효 기간은 다시 90일이 됩니다. 이미 만료된 토큰은 갱신할 수 없으므로 다시 등록해야 합니다.
    """
    return _token_response(response, get_device_id(request) or new_device_id())
