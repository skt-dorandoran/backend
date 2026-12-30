#!/usr/bin/env bash
# TURN 이미지를 운영과 같은 제한으로 띄워 시험한다. 사용법: turn/test.sh <이미지>
set -euo pipefail

image=$1
name="tmate-turn-test-$$"
secret="$(openssl rand -hex 32)"
trap 'docker rm -f "$name" >/dev/null 2>&1; docker network rm "$name" >/dev/null 2>&1; docker image rm "$name" >/dev/null 2>&1' EXIT

logged() { grep -q -- "$1" <<<"$(docker logs "$name" 2>&1)"; }

wait_for() {
  for _ in $(seq 45); do
    if logged "$1"; then return 0; fi
    sleep 1
  done
  docker logs "$name"
  return 1
}

run_test() {
  docker run --rm -i --network "$name" -e TURN_SERVER="$server" -e TURN_SECRET="$secret" -e PUBLIC_IP="$1" \
    python:3.15.3-slim python - "${@:2}" <test_turn.py
}

set_ip() { docker exec "$name" sh -c 'echo "$1" >/tmp/ip' sh "$1"; }

cd "$(dirname "$0")"
# 실제 DNS 대신 /tmp/ip에 적은 주소를 돌려준다. 나머지는 배포할 이미지 그대로다.
docker build -q -t "$name" - >/dev/null <<EOF
FROM $image
USER root
RUN printf '#!/bin/sh\ncat /tmp/ip\n' >/usr/bin/dig
USER nobody:nogroup
EOF

docker network create "$name" >/dev/null
docker run -d --name "$name" --network "$name" --memory 128m \
  --read-only --tmpfs /tmp:size=8m --tmpfs /var/lib/coturn:size=1m \
  --cap-drop ALL --security-opt no-new-privileges \
  -e TURN_HOST=turn.example.com -e TURN_SECRET="$secret" -e CHECK_SECONDS=2 "$name" >/dev/null
server="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$name")"
set_ip 198.41.0.4
wait_for "Total auth threads"
run_test 198.41.0.4

# 내부 주소나 빈 응답은 무시하고, 공인 IP가 바뀌면 새 주소를 알린다.
set_ip 192.168.0.1
sleep 4
set_ip ""
sleep 4
if logged "공인 IP 변경"; then exit 1; fi
set_ip 199.7.83.42
wait_for "공인 IP 변경: 198.41.0.4 -> 199.7.83.42"
sleep 2
run_test 199.7.83.42 TurnTest.test_relays_between_two_clients

for _ in $(seq 40); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$name")" = healthy ] && break
  sleep 1
done
[ "$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}} {{.RestartCount}}' "$name")" = "running healthy 0" ]
if logged "$secret"; then echo "로그에 비밀 값이 있습니다"; exit 1; fi
echo "TURN 시험 통과"
