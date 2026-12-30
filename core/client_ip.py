import asyncio
import ipaddress
import socket
import time

from fastapi import Request

from core.settings import settings

# 프록시 컨테이너가 다시 떠서 IP가 바뀌어도 이 시간 안에 새 IP를 찾는다.
_CACHE_SECONDS = 10
_cached: tuple[float, frozenset[str]] | None = None


async def _proxy_ips() -> frozenset[str]:
    global _cached
    now = time.monotonic()
    if _cached and now - _cached[0] < _CACHE_SECONDS:
        return _cached[1]
    try:
        found = await asyncio.get_running_loop().getaddrinfo(
            settings.TRUSTED_PROXY_HOST, None, type=socket.SOCK_STREAM
        )
        ips = frozenset(info[4][0] for info in found)
    except OSError:
        ips = frozenset()
    _cached = (now, ips)
    return ips


async def get_client_ip(request: Request) -> str:
    """요청한 IP. 지정한 프록시가 보낸 요청일 때만 X-Forwarded-For를 믿는다."""
    host = request.client.host if request.client else ""
    if not settings.TRUSTED_PROXY_HOST or host not in await _proxy_ips():
        return host
    # 앞쪽 값은 클라이언트가 꾸밀 수 있다. 프록시가 직접 붙인 마지막 값만 쓴다.
    forwarded = ",".join(request.headers.getlist("x-forwarded-for")).rpartition(",")[2].strip()
    try:
        return str(ipaddress.ip_address(forwarded))
    except ValueError:
        return host
