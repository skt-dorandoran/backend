"""등록 횟수 제한에 쓰는 클라이언트 IP 확인. 실행: python -m unittest discover -s tests"""

import asyncio
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from starlette.requests import Request  # noqa: E402

from core import client_ip  # noqa: E402

PROXY = "172.18.0.14"


def request(peer: str, *forwarded: str) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


class ClientIpTest(unittest.TestCase):
    def setUp(self):
        client_ip._cached = None
        self.addCleanup(setattr, client_ip, "_cached", None)

    def resolve(self, req, *, host="npm", ip=PROXY, error=None):
        async def run():
            lookup = AsyncMock(return_value=[(socket.AF_INET, 1, 6, "", (ip, 0))], side_effect=error)
            with patch.object(asyncio.get_running_loop(), "getaddrinfo", lookup):
                return await client_ip.get_client_ip(req)

        with patch.object(client_ip.settings, "TRUSTED_PROXY_HOST", host):
            return asyncio.run(run())

    def test_uses_last_value_from_proxy(self):
        self.assertEqual(self.resolve(request(PROXY, "1.1.1.1, 203.0.113.5")), "203.0.113.5")

    def test_joins_repeated_headers(self):
        self.assertEqual(self.resolve(request(PROXY, "1.1.1.1", "203.0.113.5")), "203.0.113.5")

    def test_ignores_header_from_other_peers(self):
        self.assertEqual(self.resolve(request("172.18.0.99", "203.0.113.5")), "172.18.0.99")

    def test_ignores_header_when_proxy_is_not_set(self):
        self.assertEqual(self.resolve(request(PROXY, "203.0.113.5"), host=""), PROXY)

    def test_falls_back_when_lookup_fails_or_value_is_invalid(self):
        self.assertEqual(self.resolve(request(PROXY, "203.0.113.5"), error=OSError()), PROXY)
        client_ip._cached = None
        self.assertEqual(self.resolve(request(PROXY, "unknown")), PROXY)

    def test_follows_changed_proxy_ip(self):
        self.resolve(request(PROXY, "203.0.113.5"))
        with patch.object(client_ip, "_CACHE_SECONDS", 0):
            self.assertEqual(self.resolve(request("172.18.0.20", "203.0.113.5"), ip="172.18.0.20"), "203.0.113.5")


if __name__ == "__main__":
    unittest.main()
