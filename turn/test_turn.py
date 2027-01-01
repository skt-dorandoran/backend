"""TURN 서버 시험. test.sh가 서버와 같은 도커 네트워크에서 실행한다. 표준 라이브러리만 쓴다."""

import base64
import hashlib
import hmac
import ipaddress
import os
import socket
import struct
import time
import unittest

SERVER = (os.environ["TURN_SERVER"], 3478)
SECRET = os.environ["TURN_SECRET"]
PUBLIC_IP = os.environ["PUBLIC_IP"]
PORTS = range(31600, 31650)
MAGIC = 0x2112A442

BINDING, ALLOCATE, REFRESH, SEND, DATA, PERMISSION = 0x001, 0x003, 0x004, 0x016, 0x017, 0x008
USERNAME, INTEGRITY, ERROR, LIFETIME, PEER, PAYLOAD = 0x0006, 0x0008, 0x0009, 0x000D, 0x0012, 0x0013
REALM, NONCE, RELAYED, FAMILY, TRANSPORT, MAPPED = 0x0014, 0x0015, 0x0016, 0x0017, 0x0019, 0x0020


def credentials(user: str, ttl: int = 60, secret: str = SECRET) -> tuple[str, str]:
    """API(services/turn_service.py)와 같은 방식으로 만든 단기 계정"""
    username = f"{int(time.time()) + ttl}:{user}"
    return username, base64.b64encode(hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()).decode()


def xor_address(ip: str, port: int, transaction: bytes) -> bytes:
    address = ipaddress.ip_address(ip)
    mask = struct.pack("!I", MAGIC) + transaction
    packed = bytes(a ^ b for a, b in zip(address.packed, mask))
    return struct.pack("!BBH", 0, 1 if address.version == 4 else 2, port ^ (MAGIC >> 16)) + packed


def read_address(value: bytes) -> tuple[str, int]:
    port = struct.unpack("!H", value[2:4])[0] ^ (MAGIC >> 16)
    return str(ipaddress.ip_address(bytes(a ^ b for a, b in zip(value[4:8], struct.pack("!I", MAGIC))))), port


class Client:
    def __init__(self, username: str = "", password: str = "") -> None:
        self.username, self.password = username, password
        self.realm = self.nonce = b""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(3)
        self.sock.connect(SERVER)
        self.received: list[dict[int, bytes]] = []

    def _send(self, kind: int, attributes: list[tuple[int, bytes]], transaction: bytes, sign: bool) -> None:
        if sign:
            attributes = attributes + [
                (USERNAME, self.username.encode()), (REALM, self.realm), (NONCE, self.nonce)
            ]
        body = b"".join(struct.pack("!HH", t, len(v)) + v + b"\0" * (-len(v) % 4) for t, v in attributes)
        if sign:
            key = hashlib.md5(b":".join([self.username.encode(), self.realm, self.password.encode()])).digest()
            head = struct.pack("!HHI", kind, len(body) + 24, MAGIC) + transaction
            body += struct.pack("!HH", INTEGRITY, 20) + hmac.new(key, head + body, hashlib.sha1).digest()
        self.sock.send(struct.pack("!HHI", kind, len(body), MAGIC) + transaction + body)

    def _receive(self) -> tuple[int, bytes, dict[int, bytes]]:
        return self._parse(self.sock.recv(4096))

    @staticmethod
    def _parse(data: bytes) -> tuple[int, bytes, dict[int, bytes]]:
        kind, length = struct.unpack("!HH", data[:4])
        attributes, offset = {}, 20
        while offset < 20 + length:
            t, size = struct.unpack("!HH", data[offset:offset + 4])
            attributes[t] = data[offset + 4:offset + 4 + size]
            offset += 4 + size + (-size % 4)
        return kind, data[8:20], attributes

    def request(self, method: int, make=lambda transaction: [], sign: bool = True) -> tuple[int, dict[int, bytes]]:
        """요청을 보내고 (오류 코드 또는 0, 속성)을 돌려준다. 첫 401에서 realm과 nonce를 받는다."""
        for attempt in range(2):
            transaction = os.urandom(12)
            self._send(method, make(transaction), transaction, sign and bool(self.nonce))
            while True:
                kind, received, attributes = self._receive()
                if received == transaction:
                    break
                self.received.append(attributes)
            code = attributes[ERROR][2] * 100 + attributes[ERROR][3] if kind & 0x0110 == 0x0110 else 0
            if code in (401, 438) and sign and not attempt and self.username:
                self.realm, self.nonce = attributes[REALM], attributes[NONCE]
                continue
            return code, attributes
        raise AssertionError

    def allocate(self, family: int | None = None) -> int:
        extra = [(FAMILY, struct.pack("!B3x", family))] if family else []
        code, attributes = self.request(ALLOCATE, lambda _: [(TRANSPORT, struct.pack("!B3x", 17)), *extra])
        if not code:
            self.relayed = read_address(attributes[RELAYED])
        return code

    def permit(self, ip: str) -> int:
        return self.request(PERMISSION, lambda transaction: [(PEER, xor_address(ip, 0, transaction))])[0]

    def send(self, peer: tuple[str, int], payload: bytes) -> None:
        transaction = os.urandom(12)
        self._send(SEND, [(PEER, xor_address(*peer, transaction)), (PAYLOAD, payload)], transaction, False)

    def close(self) -> None:
        if self.nonce:
            try:
                self.request(REFRESH, lambda _: [(LIFETIME, struct.pack("!I", 0))])
            except TimeoutError:
                pass
        self.sock.close()


class TurnTest(unittest.TestCase):
    def client(self, *account: str) -> Client:
        client = Client(*account)
        self.addCleanup(client.close)
        return client

    def test_stun_binding(self):
        client = self.client()
        code, attributes = client.request(BINDING, sign=False)
        self.assertEqual((code, read_address(attributes[MAPPED])), (0, client.sock.getsockname()))

    def test_rejects_bad_credentials(self):
        self.assertEqual(self.client().allocate(), 401)
        for name, account in {
            "expired": credentials("expired", ttl=-1),
            "other secret": credentials("other", secret="x" * 40),
            "changed name": (credentials("a")[0] + "b", credentials("a")[1]),
            "no expiry": ("webrtc", credentials("a")[1]),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.client(*account).allocate(), 401)

    def test_relays_between_two_clients(self):
        a, b = self.client(*credentials("a")), self.client(*credentials("b"))
        self.assertEqual((a.allocate(), b.allocate()), (0, 0))
        for client in (a, b):
            self.assertEqual(client.relayed[0], PUBLIC_IP)
            self.assertIn(client.relayed[1], PORTS)
            self.assertEqual(client.permit(PUBLIC_IP), 0)
        for sender, receiver in ((a, b), (b, a)):
            sender.send(receiver.relayed, b"voice")
            kind, _, attributes = receiver._receive()
            self.assertEqual((kind, attributes[PAYLOAD]), (DATA, b"voice"))
            self.assertEqual(read_address(attributes[PEER]), sender.relayed)

    def test_blocks_internal_peers(self):
        client = self.client(*credentials("inside"))
        self.assertEqual(client.allocate(), 0)
        self.assertEqual(client.permit("8.8.8.8"), 0)
        gateway = str(ipaddress.ip_network(f"{SERVER[0]}/16", strict=False)[1])
        for ip in (
            "0.0.0.0", "10.0.0.1", "100.64.0.1", "127.0.0.1", "169.254.169.254", "172.17.0.1", "172.18.0.1",
            "172.19.0.1", "192.168.0.1", "192.168.75.1", "192.168.75.218", "224.0.0.1", "255.255.255.255",
            gateway, client.sock.getsockname()[0],
        ):
            with self.subTest(ip):
                self.assertEqual(client.permit(ip), 403)

    def test_blocks_ipv6(self):
        self.assertNotEqual(self.client(*credentials("six")).allocate(family=2), 0)
        client = self.client(*credentials("mapped"))
        self.assertEqual(client.allocate(), 0)
        for ip in ("::1", "::ffff:127.0.0.1", "::ffff:192.168.75.1", "fd00::1", "2001:db8::1"):
            with self.subTest(ip):
                self.assertNotEqual(client.permit(ip), 0)

    def test_user_quota(self):
        clients = [self.client(*credentials("greedy", ttl=60 + i)) for i in range(13)]
        self.assertEqual([c.allocate() for c in clients], [0] * 12 + [486])


if __name__ == "__main__":
    unittest.main()
