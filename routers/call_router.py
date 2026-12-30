from fastapi import APIRouter, Request, Response

from core import api_docs
from core.auth import get_device_id
from schemas.call_schema import IceServersResponse
from services.turn_service import CREDENTIAL_TTL_SECONDS, create_ice_servers

router = APIRouter(prefix="/api/v1/call", tags=["call"])


@router.get(
    "/ice-servers",
    response_model=IceServersResponse,
    response_model_exclude_none=True,
    operation_id="getIceServers",
    summary="통화용 STUN, TURN 서버 조회",
    response_description="ICE 서버 목록",
    responses=api_docs.auth_errors(),
)
async def ice_servers(request: Request, response: Response):
    """
    통화를 연결할 때 쓸 STUN, TURN 서버와 한 시간 동안 쓸 수 있는 TURN 계정을 발급합니다.

    만료된 계정으로는 새로 연결할 수 없으므로 통화할 때마다 새로 받습니다.
    """
    response.headers["Cache-Control"] = "no-store"
    return IceServersResponse(
        iceServers=create_ice_servers(get_device_id(request) or "local"), expiresIn=CREDENTIAL_TTL_SECONDS
    )
