#!/usr/bin/env bash
# GitHub Actions에서 이미지와 환경변수를 운영 서버로 보낸다. 서버에서는 tmate-deploy.sh가 받는다.
# 사용법: send-image.sh <서비스> <태그> <이미지 파일> <환경변수 이름>...
# 접속 정보: DEPLOY_TARGET, DEPLOY_SSH_KEY, DEPLOY_KNOWN_HOSTS
set -euo pipefail
umask 077

service=$1 tag=$2 image=$3
shift 3

dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
printf '%s\n' "$DEPLOY_SSH_KEY" >"$dir/key"
printf '%s\n' "$DEPLOY_KNOWN_HOSTS" >"$dir/known_hosts"

# 비밀 값은 명령줄에 쓰지 않고 표준 입력으로만 보낸다.
{
  for name; do printf '%s=%s\n' "$name" "${!name}"; done
  echo "---"
  cat "$image"
} | ssh -T -F /dev/null -i "$dir/key" \
  -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$dir/known_hosts" \
  -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=8 \
  "$DEPLOY_TARGET" "deploy $service $tag"
