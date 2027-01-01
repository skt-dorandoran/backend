# github-actions 세팅

## 목적

GitHub Actions를 통한 규칙 기반 자동 배포

## 배포 순서

| 서비스 | 워크플로 | 배포되는 경우 |
| --- | --- | --- |
| `api` | [deploy-api.yml](../.github/workflows/deploy-api.yml) | 아래 두 폴더, 배포 스크립트, 문서를 뺀 파일이 바뀔 때 |
| `signaling` | [deploy-signaling.yml](../.github/workflows/deploy-signaling.yml) | `signaling/`이 바뀔 때 |
| `turn` | [deploy-turn.yml](../.github/workflows/deploy-turn.yml) | `turn/`이 바뀔 때 |

서버 스크립트: [tmate-deploy.sh](../deploy/tmate-deploy.sh). 서비스마다 잠금, 환경변수, 기록이 따로 있어 서로 영향을 주지 않습니다.

1. `build`: ARM64 러너에서 이미지를 빌드하고, 그 이미지 안에서 테스트와 기동 확인
2. `deploy`: `develop`에 푸시했을 때만 실행. 이미지와 환경변수를 SSH로 서버에 전달
3. 서버: 새 컨테이너를 `tmate-<서비스>-next`로 실행하고 헬스체크를 최대 2분 대기
4. 통과하면 이름을 `tmate-<서비스>`로 바꿔 전환하고 이전 컨테이너 종료. 실패하면 새 컨테이너만 지우고 이전 버전 유지
   - TURN은 호스트 포트를 쓰므로 이전 컨테이너를 먼저 멈춤 (10초 안팎 중단). 실패하면 이전 컨테이너를 다시 시작
5. `Check public address`: 외부 주소의 응답과, 토큰 없는 요청의 거절(401) 확인. TURN은 외부에서 실제 중계까지 시험. 연결할 수 없으면 경고만 남기므로 Nginx Proxy Manager나 공유기 설정을 확인

이미지를 SSH로 직접 보내므로 서버에 GitHub 토큰이나 레지스트리 로그인이 필요 없습니다.

## 컨테이너

| 이름 | 네트워크 | 포트 | 메모리 / CPU |
| --- | --- | --- | --- |
| `tmate-api` | `rigizer` | 8000 (호스트에는 열지 않음) | 512MB / 1.5개 |
| `tmate-signaling` | `rigizer` | 8080 (호스트에는 열지 않음) | 192MB / 0.5개 |
| `tmate-turn` | `tmate-turn` (전용) | 호스트의 3478 TCP·UDP, 31600-31649 UDP | 128MB / 1개 |

모두 일반 사용자로 실행하고 리눅스 권한(capability)을 모두 뺍니다. 로그는 10MB씩 3개, 재시작 정책은 `unless-stopped`입니다.

## 서버 폴더

`~/Desktop/docker/tmate/`

| 경로 | 내용 |
| --- | --- |
| `tmate-deploy.sh` | 배포 스크립트 |
| `.env`, `signaling.env`, `turn.env` | API, 시그널링, TURN의 운영 환경변수 (권한 600). 배포할 때마다 GitHub 값으로 새로 쓰므로 직접 고치지 않음 |
| `state/`, `state/signaling/`, `state/turn/` | API, 시그널링, TURN의 배포 상태 |
| `state/**/history.log` | 배포 기록 |
| `state/**/last-failure.log` | 마지막으로 실패한 컨테이너의 로그. Actions 로그는 공개되므로 서버에만 남김 |
| `backup/` | 처음 설치할 때 백업한 파일 |

## Secrets, Variables 등록

`Settings` - `Environments` - `production`의 Secrets (`develop` 브랜치만 사용 가능)

| 이름 | 내용 | 만드는 방법 |
| --- | --- | --- |
| `DEPLOY_TARGET` | 접속 주소 | `ssh://사용자@호스트:포트` |
| `DEPLOY_SSH_KEY` | 배포 전용 SSH 비밀 키 | 아래 '배포 키' 참고 |
| `DEPLOY_KNOWN_HOSTS` | 서버의 호스트 키 | `ssh-keyscan -t ed25519 -p 포트 호스트`. 서버의 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`와 지문 대조 |
| `AUTH_SECRET` | 토큰 서명 키 | `openssl rand -hex 32` |
| `AUTH_ACCESS_CODES` | 앱에 입력할 접속 코드 | `openssl rand -hex 6` (여러 개면 쉼표로 연결) |
| `TURN_SECRET` | TURN 단기 계정을 만드는 키 | `openssl rand -hex 32` |

`Settings` - `Secrets and variables` - `Actions`

- Secrets: `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, `ELEVENLABS_API_KEY` (발급 방법: [README](../README.md#api-키-발급))
- Variables와 `production` 환경의 Secrets에 같은 값으로: `TURN_HOST` (`deploy-turn`은 로그에서 가려지도록 Secret을 사용. 공인 IP를 가리키는 도메인. 운영은 `rigizer.duckdns.org`)
- Variables (없으면 코드 기본값): `DEEPGRAM_MODEL`, `DEEPGRAM_LANGUAGE`, `DEEPGRAM_ENDPOINTING_MS`, `OPENAI_MODEL`, `OPENAI_BASE_URL`, `ELEVENLABS_TTS_MODEL_ID`, `ELEVENLABS_BASE_URL`
- 예비 AI 서비스 (없으면 사용 안 함): Secret `OPENAI_FALLBACK_API_KEY`, Variables `OPENAI_FALLBACK_MODEL`, `OPENAI_FALLBACK_BASE_URL`

같은 이름의 Secret이 `production` 환경에도 있으면 그 값을 씁니다. 현재 `OPENAI_API_KEY`는 `production`에 등록한 NVIDIA 키입니다.

값을 바꾼 뒤에는 `Actions` - 해당 워크플로 - `Run workflow`로 다시 배포해야 적용됩니다. 두 서비스가 같은 값을 쓰는 `AUTH_SECRET`(API, 시그널링)과 `TURN_SECRET`(API, TURN)은 둘 다 다시 배포합니다. `SERVER_*` Secrets와 `APP_DIR` 등 나머지 Variables는 이전 서버용이며 사용하지 않습니다.

## 운영 명령 (서버에서 실행)

```
cd ~/Desktop/docker/tmate
./tmate-deploy.sh status                # 서비스별 현재와 직전 버전
./tmate-deploy.sh rollback signaling    # 직전 버전으로 되돌리기 (api, signaling, turn)
docker logs --tail 100 tmate-signaling
```

- 되돌린 뒤 `develop`에 푸시하면 새 버전이 다시 배포되므로, 문제가 된 커밋도 되돌려야 함
- 접속 코드 확인: `grep AUTH_ACCESS_CODES .env`

## 서버를 새로 구성할 때

1. `~/Desktop/docker/tmate/`를 만들고(권한 700) `deploy/tmate-deploy.sh`를 복사한 뒤 `chmod 700`
2. 배포 키 등록
3. Secrets 등록 후 `Run workflow` 실행
4. [Nginx Proxy Manager에 API와 시그널링 주소 등록](03_nginx-proxy-manager.md)
5. [공유기에서 TURN 포트 열기](05_turn.md)

`tmate-deploy.sh`를 고쳐도 서버에는 자동으로 반영되지 않습니다. 배포 키로 서버 스크립트를 바꿀 수 없게 한 것이므로 직접 복사합니다.

### 배포 키

```
ssh-keygen -t ed25519 -N '' -C tmate-deploy -f tmate-deploy
```

서버의 `~/.ssh/authorized_keys`에 아래 한 줄을 추가합니다. 이 키로는 배포 스크립트만 실행할 수 있고 셸, 포트 전달, 다른 명령은 막힙니다. 받는 명령은 `deploy <api|signaling|turn> <태그>`뿐이며 컨테이너 실행 옵션은 서버 스크립트에 고정되어 있습니다.

```
restrict,command="/home/사용자/Desktop/docker/tmate/tmate-deploy.sh ssh" ssh-ed25519 AAAA... tmate-deploy
```

비밀 키는 `gh secret set DEPLOY_SSH_KEY --env production < tmate-deploy`로 등록하고 바로 지웁니다. 키를 바꿀 때는 같은 방법으로 새로 만들고 이전 줄을 지웁니다.
