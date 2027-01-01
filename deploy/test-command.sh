#!/usr/bin/env bash
# 배포 키로 받은 명령 중 정해진 형식만 통과하는지 시험한다. 도커는 가짜 명령으로 바꿔 실제로 실행하지 않는다.
set -euo pipefail
cd "$(dirname "$0")"

dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
# PATH를 스크립트가 정하므로 그 부분만 바꾼 사본을 쓴다.
sed "s|PATH=/usr/local/bin|PATH=$dir/bin:/usr/local/bin|" tmate-deploy.sh >"$dir/tmate-deploy.sh"
mkdir "$dir/bin"
printf '#!/bin/sh\necho "$*" >>"%s/docker.log"\nexit 1\n' "$dir" >"$dir/bin/docker"
chmod +x "$dir/bin/docker"

run() { SSH_ORIGINAL_COMMAND="$1" bash "$dir/tmate-deploy.sh" ssh 2>&1 <<<"${2:-}" || true; }
tag="$(printf 'a%.0s' {1..40})-1-1"

for command in "" "deploy" "deploy $tag" "deploy api" "deploy npm $tag" "deploy api $tag x" "deploy  api $tag" \
  "deploy api $tag;id" "deploy api;id $tag" "deploy ../api $tag" "deploy api $tag"$'\n'"id" "rollback api" "status" \
  "deploy api ${tag^^}" "deploy api latest" " deploy api $tag"; do
  [[ "$(run "$command")" == *"허용하지 않는 명령입니다"* ]] || { echo "거절하지 않음: $command"; exit 1; }
done
[ ! -e "$dir/docker.log" ]

# 서비스마다 정해진 환경변수만 받는다.
for service in api signaling turn; do
  [[ "$(run "deploy $service $tag" "---")" == *"비어 있습니다"* ]] || { echo "$service: 빈 값을 받음"; exit 1; }
  [[ "$(run "deploy $service $tag" "LD_PRELOAD=x")" == *"허용하지 않는 환경변수"* ]] || { echo "$service: 다른 이름을 받음"; exit 1; }
done
[[ "$(run "deploy signaling $tag" "OPENAI_API_KEY=x")" == *"허용하지 않는 환경변수"* ]]

# API 워크플로가 보내는 이름을 서버 스크립트가 모두 받는다.
names="$(sed -n '/send-image.sh api/,/^$/p' ../.github/workflows/deploy-api.yml | grep -oE '[A-Z][A-Z_]+[A-Z]' | grep -v '^TAG$')"
grep -qx OPENAI_BASE_URL <<<"$names"
[[ "$(run "deploy api $tag" "$(sed 's/$/=/' <<<"$names")"$'\n---')" == *"비어 있습니다"* ]] || { echo "api: 워크플로의 환경변수를 거절함"; exit 1; }
echo "명령 확인 통과"
