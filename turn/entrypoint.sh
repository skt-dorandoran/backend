#!/bin/bash
# 공인 IP를 넣어 coturn을 실행하고, IP가 바뀌면 다시 시작한다.
# coturn은 실행 중에 external-ip를 바꿀 수 없다. IP가 바뀌면 기존 중계도 이미 끊긴 상태다.
set -euo pipefail
umask 077

: "${TURN_HOST:?공인 IP를 가리키는 도메인이 필요합니다}"
[ "${#TURN_SECRET}" -ge 32 ] || { echo "TURN_SECRET이 없거나 32자보다 짧습니다" >&2; exit 1; }
CHECK_SECONDS="${CHECK_SECONDS:-60}"
CONF=/tmp/turnserver.conf
PRIVATE_IP="$(hostname -i | awk '{ print $1 }')"

public_ip() {
  local ip
  ip="$(dig +short +time=3 +tries=2 A "$TURN_HOST" 2>/dev/null | grep -Ex '([0-9]{1,3}\.){3}[0-9]{1,3}' | tail -n 1)" || return 1
  # 잘못된 DNS 응답으로 내부 주소를 알리지 않는다.
  [[ ! "$ip" =~ ^(0|10|127|169\.254|192\.168|172\.(1[6-9]|2[0-9]|3[01])|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])|22[4-9]|2[3-5][0-9])\. ]] || return 1
  echo "$ip"
}

start() {
  {
    cat /etc/coturn/turnserver.conf
    echo "realm=$TURN_HOST"
    echo "static-auth-secret=$TURN_SECRET"
    echo "listening-ip=$PRIVATE_IP"
    echo "relay-ip=$PRIVATE_IP"
    # 두 사람이 모두 중계를 쓰면 이 컨테이너의 중계 포트끼리 주고받아야 한다.
    # coturn이 여기 적은 컨테이너 IP만 denied-peer-ip에서 예외로 둔다. 컨테이너에는 coturn만 있다.
    echo "external-ip=$current/$PRIVATE_IP"
  } >"$CONF"
  turnserver -c "$CONF" &
  pid=$!
}

stop() {
  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
}

until current="$(public_ip)"; do
  echo "$TURN_HOST 의 공인 IP를 찾지 못해 다시 시도합니다"
  sleep 5
done
trap 'stop; exit 0' TERM INT
echo "공인 IP: $current"
start

while kill -0 "$pid" 2>/dev/null; do
  sleep "$CHECK_SECONDS" &
  wait -n "$pid" "$!" || true
  # 조회에 실패하면 지금 주소를 그대로 쓴다.
  latest="$(public_ip)" || continue
  if [ "$latest" != "$current" ]; then
    echo "공인 IP 변경: $current -> $latest"
    current="$latest"
    stop
    start
  fi
done
echo "coturn이 종료되었습니다" >&2
exit 1
