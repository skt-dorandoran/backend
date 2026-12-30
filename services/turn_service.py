import base64
import hashlib
import hmac
import time

from core.settings import settings

CREDENTIAL_TTL_SECONDS = 60 * 60
MIN_SECRET_LENGTH = 32
PORT = 3478


def check_turn_settings() -> None:
    """TURN 설정이 잘못되면 서버를 띄우지 않는다. 메시지에 설정값을 담지 않는다."""
    secret = settings.TURN_SECRET.get_secret_value()
    if bool(settings.TURN_HOST) != bool(secret):
        raise RuntimeError("TURN_HOST와 TURN_SECRET은 함께 설정해야 합니다")
    if secret and len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(f"TURN_SECRET이 {MIN_SECRET_LENGTH}자보다 짧습니다")


check_turn_settings()


def create_ice_servers(device_id: str) -> list[dict]:
    """STUN 서버와, 기기마다 한 시간만 쓸 수 있는 TURN 계정을 만든다. (coturn의 use-auth-secret 방식)"""
    if not settings.TURN_HOST:
        return []
    # 사용자 이름은 암호화되지 않은 채로 전송되므로 기기 ID를 그대로 쓰지 않는다. 같은 기기는 항상 같아
    # TURN 서버가 기기별 사용량을 제한할 수 있다.
    user = hashlib.sha256(f"turn:{device_id}".encode()).hexdigest()[:16]
    username = f"{int(time.time()) + CREDENTIAL_TTL_SECONDS}:{user}"
    digest = hmac.new(settings.TURN_SECRET.get_secret_value().encode(), username.encode(), hashlib.sha1).digest()
    address = f"{settings.TURN_HOST}:{PORT}"
    return [
        {"urls": [f"stun:{address}"]},
        {
            "urls": [f"turn:{address}?transport=udp", f"turn:{address}?transport=tcp"],
            "username": username,
            "credential": base64.b64encode(digest).decode(),
        },
    ]
