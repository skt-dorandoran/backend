"""서버 밖의 인터넷에서 TURN 서버를 시험한다. deploy-turn.yml이 배포한 뒤 실행한다.

test_turn.py의 두 클라이언트 중계는 컨테이너 안에서 오가므로 공유기의 중계 포트 전달을 확인하지 못한다.
여기서는 TURN을 쓰지 않는 소켓이 공인 주소의 중계 포트와 직접 주고받는다.
"""

import ipaddress
import socket
import struct
import time
import unittest

import test_turn as turn

PACKETS = 50
ALLOCATIONS = 12


class TcpClient(turn.Client):
    def __init__(self, username: str = "", password: str = "") -> None:
        super().__init__(username, password)
        self.sock.close()
        self.sock = socket.create_connection(turn.SERVER, timeout=5)

    def _read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            part = self.sock.recv(size - len(data))
            if not part:
                raise ConnectionError("연결이 끊겼습니다")
            data += part
        return data

    def _receive(self):
        head = self._read(20)
        return self._parse(head + self._read(struct.unpack("!H", head[2:4])[0]))


class ExternalTest(unittest.TestCase):
    def client(self, *account: str, kind=turn.Client) -> turn.Client:
        client = kind(*account)
        self.addCleanup(client.close)
        return client

    def peer(self, relayed: tuple[str, int]) -> tuple[socket.socket, str]:
        """중계 포트와 직접 주고받는 상대의 소켓과 공인 IP"""
        client = self.client()
        code, attributes = client.request(turn.BINDING, sign=False)
        self.assertEqual(code, 0)
        client.sock.connect(relayed)
        return client.sock, turn.read_address(attributes[turn.MAPPED])[0]

    def exchange(self, client: turn.Client, packets: int) -> tuple[int, int]:
        """상대 -> 중계 포트 -> 클라이언트, 그 반대 방향으로 보내고 받은 개수를 돌려준다."""
        sock, ip = self.peer(client.relayed)
        self.assertEqual(client.permit(ip), 0)
        inbound, outbound, address = set(), set(), None
        for i in range(packets):
            sock.send(b"in%d" % i)
            time.sleep(0.02)
        client.sock.settimeout(2)
        try:
            while len(inbound) < packets:
                kind, _, attributes = client._receive()
                if kind == turn.DATA:
                    inbound.add(attributes[turn.PAYLOAD])
                    address = turn.read_address(attributes[turn.PEER])
        except TimeoutError:
            pass
        if address:
            for i in range(packets):
                client.send(address, b"out%d" % i)
                time.sleep(0.02)
            try:
                while len(outbound) < packets:
                    outbound.add(sock.recv(2048))
            except TimeoutError:
                pass
        client.sock.settimeout(5)
        return len(inbound), len(outbound)

    def test_stun_udp(self):
        code, attributes = self.client().request(turn.BINDING, sign=False)
        self.assertEqual(code, 0)
        self.assertTrue(ipaddress.ip_address(turn.read_address(attributes[turn.MAPPED])[0]).is_global)

    def test_stun_tcp(self):
        self.assertEqual(self.client(kind=TcpClient).request(turn.BINDING, sign=False)[0], 0)

    def test_relay(self):
        for name, kind in (("udp", turn.Client), ("tcp", TcpClient)):
            with self.subTest(name):
                client = self.client(*turn.credentials(f"external-{name}"), kind=kind)
                self.assertEqual(client.allocate(), 0)
                self.assertEqual(client.relayed[0], turn.PUBLIC_IP)
                self.assertIn(client.relayed[1], turn.PORTS)
                received = self.exchange(client, PACKETS)
                print(f"{name}: 받은 패킷 {received[0]}/{PACKETS}, 보낸 패킷 {received[1]}/{PACKETS}")
                self.assertGreaterEqual(min(received), PACKETS * 0.9)

    def test_relay_ports(self):
        """중계 포트 여러 개가 공유기에서 전달되는지 확인한다."""
        opened, closed = [], []
        for i in range(ALLOCATIONS):
            client = self.client(*turn.credentials(f"external-port-{i}"))
            self.assertEqual(client.allocate(), 0)
            (opened if min(self.exchange(client, 3)) else closed).append(client.relayed[1])
        print(f"전달되는 중계 포트: {sorted(opened)}")
        self.assertEqual(closed, [])

    def test_blocks_internal_peers(self):
        client = self.client(*turn.credentials("external-inside"))
        self.assertEqual(client.allocate(), 0)
        for ip in (
            "0.0.0.0", "10.0.0.1", "100.64.0.1", "127.0.0.1", "169.254.169.254", "172.17.0.1", "172.20.0.1",
            "192.168.0.1", "192.168.75.1", "192.168.75.218", "224.0.0.1", "255.255.255.255",
        ):
            with self.subTest(ip):
                self.assertEqual(client.permit(ip), 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
