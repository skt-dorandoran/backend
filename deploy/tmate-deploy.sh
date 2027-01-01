#!/usr/bin/env bash
# T.mate 배포 스크립트. 운영 서버의 ~/Desktop/docker/tmate/에 두고 실행한다.
# 사용법과 설치 방법: service-setting/04_github-actions.md
#
#   tmate-deploy.sh ssh                 GitHub Actions의 SSH 키가 실행하는 유일한 명령 (authorized_keys에 지정)
#   tmate-deploy.sh status              서비스별 현재 버전과 상태 확인
#   tmate-deploy.sh rollback <서비스>   직전 버전으로 되돌리기
#
# 서비스: api, signaling, turn. 서로 따로 배포하며 다른 서비스의 컨테이너는 건드리지 않는다.
# SSH로는 "deploy <서비스> <커밋 SHA>-<실행 번호>-<시도 횟수>" 하나만 받는다.
# 표준 입력: 환경변수(이름=값) 여러 줄, "---" 한 줄, docker save | gzip 결과

set -Eeuo pipefail
umask 077
export LC_ALL=C PATH=/usr/local/bin:/usr/bin:/bin

BASE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
# 이 컨테이너가 보낸 X-Forwarded-For만 믿는다. IP가 바뀌어도 이름으로 찾는다.
PROXY="${TMATE_PROXY:-npm}"
SERVICES=(api signaling turn)

TAG_PATTERN='^[0-9a-f]{40}-[0-9]{1,20}-[0-9]{1,4}$'
COMMAND_PATTERN="^deploy (api|signaling|turn) (${TAG_PATTERN:1:-1})$"
MAX_IMAGE_BYTES=$((1024 * 1024 * 1024))
MIN_FREE_KB=$((3 * 1024 * 1024))
HEALTH_TIMEOUT="${TMATE_HEALTH_TIMEOUT:-120}"
# 프록시가 이전 컨테이너의 주소를 기억하는 시간(10초)보다 길게 둔다.
DRAIN_SECONDS=12

# 서비스마다 다른 값. 컨테이너 실행 옵션은 여기서만 정하고 SSH로는 받지 않는다.
# 시험할 때만 TMATE_*로 다른 이름을 준다. SSH 접속에서는 환경변수를 넘길 수 없다.
configure() {
  NAME="${TMATE_NAME:-tmate}-$1"
  NETWORK="${TMATE_NETWORK:-rigizer}"
  STATE_DIR="$BASE_DIR/state/$1"
  ENV_FILE="$BASE_DIR/$1.env"
  # overlap: 새 컨테이너가 준비된 뒤 전환한다. replace: 호스트 포트를 쓰므로 이전 컨테이너를 먼저 멈춘다.
  SWITCH=overlap
  OPTIONAL_KEYS=()
  case "$1" in
    api)
      STATE_DIR="$BASE_DIR/state"
      ENV_FILE="$BASE_DIR/.env"
      REQUIRED_KEYS=(AUTH_SECRET AUTH_ACCESS_CODES DEEPGRAM_API_KEY OPENAI_API_KEY ELEVENLABS_API_KEY)
      OPTIONAL_KEYS=(DEEPGRAM_MODEL DEEPGRAM_LANGUAGE DEEPGRAM_ENDPOINTING_MS OPENAI_MODEL OPENAI_BASE_URL
        OPENAI_FALLBACK_API_KEY OPENAI_FALLBACK_MODEL OPENAI_FALLBACK_BASE_URL
        ELEVENLABS_TTS_MODEL_ID ELEVENLABS_BASE_URL TURN_HOST TURN_SECRET)
      RUN_OPTIONS=(--memory 512m --memory-swap 512m --cpus 1.5 --pids-limit 200
        -e ENV=production -e TRUSTED_PROXY_HOST="$PROXY")
      ;;
    signaling)
      REQUIRED_KEYS=(AUTH_SECRET)
      RUN_OPTIONS=(--memory 192m --memory-swap 192m --cpus 0.5 --pids-limit 50 --read-only)
      ;;
    turn)
      # 다른 컨테이너와 통신하지 못하도록 전용 네트워크를 쓴다.
      NETWORK="${TMATE_NETWORK:-tmate-turn}"
      SWITCH=replace
      REQUIRED_KEYS=(TURN_HOST TURN_SECRET)
      # 포트는 turn/turnserver.conf, 공유기의 포트 전달과 같아야 한다.
      RUN_OPTIONS=(--memory 128m --memory-swap 128m --cpus 1 --pids-limit 50
        --read-only --tmpfs /tmp:size=8m --tmpfs /var/lib/coturn:size=1m
        -p 0.0.0.0:3478:3478/udp -p 0.0.0.0:3478:3478/tcp -p 0.0.0.0:31600-31649:31600-31649/udp)
      ;;
    *) die "없는 서비스입니다" ;;
  esac
  IMAGE="$NAME"
  NEXT="$NAME-next"
  OLD="$NAME-old"
}

WORK=""
TAG=""

# 접속이 끊겨 출력하지 못해도 배포는 이어 간다.
log() { echo "==> $*" 2>/dev/null || true; }
die() { echo "Error: $*" >&2 || true; exit 1; }

exists() { docker container inspect "$1" >/dev/null 2>&1; }
health() { docker container inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$1" 2>/dev/null || true; }
image_of() { docker container inspect -f '{{.Config.Image}}' "$1" 2>/dev/null || true; }

on_exit() {
  local status=$?
  trap - EXIT
  set +e
  if exists "$NEXT"; then docker rm -f "$NEXT" >/dev/null 2>&1; fi
  recover
  if [ "$status" -ne 0 ] && [ -n "$TAG" ] && [ "$(image_of "$NAME")" != "$IMAGE:$TAG" ] \
    && [ "$(cat "$STATE_DIR/previous" 2>/dev/null)" != "$TAG" ]; then
    docker image rm "$IMAGE:$TAG" >/dev/null 2>&1
  fi
  [ -n "$WORK" ] && rm -rf -- "$WORK"
  exit "$status"
}

# 이름을 바꾸는 도중 끊겼으면 이전 컨테이너를 제자리로 돌린다.
recover() {
  exists "$OLD" || return 0
  if [ "$(health "$NAME")" = "running healthy" ]; then
    docker rm -f "$OLD" >/dev/null
    return 0
  fi
  log "이전 버전으로 복구"
  if exists "$NAME"; then docker rm -f "$NAME" >/dev/null; fi
  docker rename "$OLD" "$NAME"
  docker update --restart unless-stopped "$NAME" >/dev/null
  docker start "$NAME" >/dev/null
}

prepare() {
  mkdir -p "$STATE_DIR"
  exec 9>"$STATE_DIR/lock"
  flock -n 9 || die "다른 배포가 진행 중입니다"
  # 비정상 종료(전원 차단 등)로 남은 임시 폴더를 치운다.
  rm -rf -- "$STATE_DIR"/work.*
  WORK="$(mktemp -d "$STATE_DIR/work.XXXXXX")"
  trap on_exit EXIT
  trap 'exit 1' HUP INT TERM
  trap '' PIPE
  recover
}

contains() {
  local needle=$1 item
  shift
  for item; do [ "$item" = "$needle" ] && return 0; done
  return 1
}

# 정해진 이름만 받고, 오류 메시지에는 값을 쓰지 않는다.
read_env() {
  local line key value count=0 seen=" "
  while IFS= read -r -t 60 line; do
    [ "$line" = "---" ] && break
    count=$((count + 1))
    [ "$count" -le 50 ] || die "환경변수가 너무 많습니다"
    [[ "$line" == *=* ]] || die "환경변수 형식이 올바르지 않습니다 ($count번째 줄)"
    key="${line%%=*}"
    value="${line#*=}"
    contains "$key" "${REQUIRED_KEYS[@]}" "${OPTIONAL_KEYS[@]}" || die "허용하지 않는 환경변수입니다 ($count번째 줄)"
    [[ "$seen" != *" $key "* ]] || die "${key}가 두 번 들어왔습니다"
    seen+="$key "
    [ "${#value}" -le 1024 ] || die "${key}가 너무 깁니다"
    [[ "$value" =~ ^[[:graph:]\ ]*$ ]] || die "${key}에 쓸 수 없는 문자가 있습니다"
    [ -n "$value" ] && printf '%s=%s\n' "$key" "$value" >>"$WORK/env"
  done
  [ "${line:-}" = "---" ] || die "환경변수 끝 표시가 없습니다"
  for key in "${REQUIRED_KEYS[@]}"; do
    grep -q "^$key=." "$WORK/env" 2>/dev/null || die "${key}가 비어 있습니다"
  done
}

# 다른 서비스의 이미지 태그를 덮어쓰지 못하도록 파일에 든 이름을 먼저 확인한다.
check_archive() {
  python3 -I - "$1" "$IMAGE" "$2" <<'PY'
import json, sys, tarfile

path, image, tag = sys.argv[1:]
wanted = f"{image}:{tag}"
try:
    metadata = {}
    with tarfile.open(path, "r:gz") as tar:
        total = 0
        for member in tar:
            total += member.size
            if total > 4 * 1024**3:
                sys.exit("too large")
            name = member.name.removeprefix("./")
            if name in ("manifest.json", "index.json"):
                if name in metadata or not member.isreg() or member.size > 1024**2:
                    sys.exit("bad metadata")
                metadata[name] = json.load(tar.extractfile(member))
    manifest = metadata["manifest.json"]
    if len(manifest) != 1 or manifest[0]["RepoTags"] != [wanted]:
        sys.exit("unexpected tag")
    entries = metadata.get("index.json", {}).get("manifests", [])
    if len(entries) > 1:
        sys.exit("unexpected index")
    for entry in entries:
        notes = entry.get("annotations", {})
        if notes.get("io.containerd.image.name", f"docker.io/library/{wanted}") != f"docker.io/library/{wanted}":
            sys.exit("unexpected name")
        if notes.get("org.opencontainers.image.ref.name", tag) != tag:
            sys.exit("unexpected ref")
except (tarfile.TarError, OSError, EOFError, ValueError, KeyError, TypeError, AttributeError):
    sys.exit("invalid archive")
PY
}

start_next() {
  local tag=$1 env_file=$2
  if exists "$NEXT"; then docker rm -f "$NEXT" >/dev/null; fi
  if [ "$NETWORK" = tmate-turn ] && ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
    docker network create "$NETWORK" >/dev/null
  fi
  # 헬스체크를 통과한 뒤에 재시작 정책을 켠다.
  docker run -d --name "$NEXT" \
    --pull never \
    --network "$NETWORK" \
    --restart no \
    --cap-drop ALL --security-opt no-new-privileges \
    --log-driver json-file --log-opt max-size=10m --log-opt max-file=3 \
    --env-file "$env_file" \
    "${RUN_OPTIONS[@]}" \
    "$IMAGE:$tag" >/dev/null
}

wait_healthy() {
  local name=$1 state deadline=$((SECONDS + HEALTH_TIMEOUT))
  while [ "$SECONDS" -lt "$deadline" ]; do
    state="$(health "$name")"
    case "$state" in
      "running healthy") return 0 ;;
      "running starting") sleep 2 ;;
      *) break ;;
    esac
  done
  echo "Error: 헬스체크 실패 (${state:-없음})" >&2 || true
  # 로그는 서버에만 남긴다. Actions 로그는 누구나 볼 수 있다.
  docker logs --tail 200 "$name" >"$STATE_DIR/last-failure.log" 2>&1 || true
  echo "컨테이너 로그: 서버의 ${STATE_DIR#"$BASE_DIR/"}/last-failure.log" >&2 || true
  return 1
}

# 새 버전이 정상일 때만 이름을 바꿔 연결을 넘긴다. 실패하면 on_exit가 이전 버전을 되돌린다.
switch() {
  local tag=$1 env_file=$2 previous=""
  previous="$(image_of "$NAME")"
  if [ "$SWITCH" = replace ] && exists "$NAME"; then
    log "이전 버전 멈춤"
    docker rename "$NAME" "$OLD"
    docker stop -t 10 "$OLD" >/dev/null
  fi
  log "새 버전 실행"
  start_next "$tag" "$env_file"
  wait_healthy "$NEXT" || die "새 버전을 띄우지 못해 이전 버전을 유지합니다"

  trap '' HUP INT TERM
  log "연결 전환"
  if exists "$NAME"; then
    docker rename "$NAME" "$OLD"
  fi
  docker rename "$NEXT" "$NAME"
  docker update --restart unless-stopped "$NAME" >/dev/null
  if exists "$OLD"; then
    if [ "$SWITCH" = overlap ]; then sleep "$DRAIN_SECONDS"; fi
    [ "$(health "$NAME")" = "running healthy" ] || die "전환 직후 새 버전이 멈췄습니다"
    docker stop -t 20 "$OLD" >/dev/null
    docker rm "$OLD" >/dev/null
  fi

  if [ "$env_file" != "$ENV_FILE" ]; then
    install -m 600 "$env_file" "$ENV_FILE.tmp"
    mv -f "$ENV_FILE.tmp" "$ENV_FILE"
  fi
  if [[ "$previous" == "$IMAGE:"* ]] && [ "$previous" != "$IMAGE:$tag" ]; then
    echo "${previous#"$IMAGE:"}" >"$STATE_DIR/previous"
  fi
  echo "$(date '+%F %T') $tag" >>"$STATE_DIR/history.log"
  clean_images "$tag"
  log "완료: $tag"
}

# 우리 이미지 중 현재와 직전 버전만 남긴다.
clean_images() {
  local current=$1 previous tag
  previous="$(cat "$STATE_DIR/previous" 2>/dev/null || true)"
  docker image ls "$IMAGE" --format '{{.Tag}}' | while IFS= read -r tag; do
    [[ "$tag" =~ $TAG_PATTERN ]] || continue
    [ "$tag" = "$current" ] || [ "$tag" = "$previous" ] || docker image rm "$IMAGE:$tag" >/dev/null || true
  done
}

deploy() {
  TAG=$1
  local free
  prepare
  free="$(df -Pk "$BASE_DIR" | awk 'NR == 2 { print $4 }')"
  [ "$free" -ge "$MIN_FREE_KB" ] || die "디스크 여유 공간이 부족합니다"

  read_env
  log "이미지 받기"
  timeout 900 head -c "$((MAX_IMAGE_BYTES + 1))" >"$WORK/image.tar.gz" || die "이미지를 받지 못했습니다"
  [ "$(stat -c %s "$WORK/image.tar.gz")" -le "$MAX_IMAGE_BYTES" ] || die "이미지가 너무 큽니다"
  check_archive "$WORK/image.tar.gz" "$TAG" || die "이미지 파일이 올바르지 않습니다"
  docker load -q -i "$WORK/image.tar.gz" >/dev/null || die "이미지를 불러오지 못했습니다"
  rm -f -- "$WORK/image.tar.gz"
  switch "$TAG" "$WORK/env"
}

rollback() {
  local tag
  prepare
  tag="$(cat "$STATE_DIR/previous" 2>/dev/null || true)"
  [[ "$tag" =~ $TAG_PATTERN ]] || die "되돌릴 버전이 없습니다"
  [ -f "$ENV_FILE" ] || die ".env가 없습니다"
  switch "$tag" "$ENV_FILE"
}

status() {
  local service
  for service in "${SERVICES[@]}"; do
    configure "$service"
    echo "[$service]"
    echo "현재: $(image_of "$NAME") ($(health "$NAME"))"
    echo "직전: $(cat "$STATE_DIR/previous" 2>/dev/null || echo 없음)"
  done
}

main() {
  case "${1:-}" in
    ssh)
      [[ "${SSH_ORIGINAL_COMMAND:-}" =~ $COMMAND_PATTERN ]] || die "허용하지 않는 명령입니다"
      local service="${BASH_REMATCH[1]}" tag="${BASH_REMATCH[2]}"
      configure "$service"
      deploy "$tag"
      ;;
    rollback)
      contains "${2:-}" "${SERVICES[@]}" || die "사용법: $(basename "$0") rollback <${SERVICES[*]}>"
      configure "$2"
      rollback
      ;;
    status) status ;;
    *) die "사용법: $(basename "$0") status | rollback <서비스>" ;;
  esac
}

main "$@"
