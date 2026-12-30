# github-actions 세팅

## 목적

GitHub Actions를 통한 규칙 기반 자동 배포

## 배포 순서

워크플로: [deploy-api.yml](../.github/workflows/deploy-api.yml), 서버 스크립트: [tmate-deploy.sh](../deploy/tmate-deploy.sh)

1. `build`: ARM64 러너에서 이미지를 빌드하고, 그 이미지 안에서 테스트와 기동 확인
2. `deploy`: `develop`에 푸시했을 때만 실행. 이미지와 환경변수를 SSH로 서버에 전달
3. 서버: 새 컨테이너를 `tmate-api-next`로 실행하고 헬스체크를 최대 2분 대기
4. 통과하면 이름을 `tmate-api`로 바꿔 전환하고 이전 컨테이너 종료. 실패하면 새 컨테이너만 지우고 이전 버전 유지
5. `Check public address`: 외부 HTTPS 주소의 응답과, 토큰 없는 요청의 거절(401) 확인. 주소에 연결할 수 없으면 경고만 남기므로 Nginx Proxy Manager 설정을 확인

이미지를 SSH로 직접 보내므로 서버에 GitHub 토큰이나 레지스트리 로그인이 필요 없습니다.

## 컨테이너

| 항목 | 값 |
| --- | --- |
| 이름 / 네트워크 / 포트 | `tmate-api` / `rigizer` / 8000 (호스트에는 열지 않음) |
| 제한 | 메모리 512MB, CPU 1.5개, 로그 10MB씩 3개 |
| 재시작 | `unless-stopped` |

## 서버 폴더

`~/Desktop/docker/tmate/`

| 경로 | 내용 |
| --- | --- |
| `tmate-deploy.sh` | 배포 스크립트 |
| `.env` | 운영 환경변수 (권한 600). 배포할 때마다 GitHub 값으로 새로 쓰므로 직접 고치지 않음 |
| `state/history.log` | 배포 기록 |
| `state/last-failure.log` | 마지막으로 실패한 컨테이너의 로그. Actions 로그는 공개되므로 서버에만 남김 |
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

`Settings` - `Secrets and variables` - `Actions`

- Secrets: `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, `ELEVENLABS_API_KEY` (발급 방법: [README](../README.md#api-키-발급))
- Variables (없으면 코드 기본값): `DEEPGRAM_MODEL`, `DEEPGRAM_LANGUAGE`, `DEEPGRAM_ENDPOINTING_MS`, `OPENAI_MODEL`, `ELEVENLABS_TTS_MODEL_ID`, `ELEVENLABS_BASE_URL`

값을 바꾼 뒤에는 `Actions` - `deploy-api` - `Run workflow`로 다시 배포해야 적용됩니다. `SERVER_*` Secrets와 `APP_DIR` 등 나머지 Variables는 이전 서버용이며 사용하지 않습니다.

## 운영 명령 (서버에서 실행)

```
cd ~/Desktop/docker/tmate
./tmate-deploy.sh status      # 현재와 직전 버전
./tmate-deploy.sh rollback    # 직전 버전으로 되돌리기
docker logs --tail 100 tmate-api
```

- 되돌린 뒤 `develop`에 푸시하면 새 버전이 다시 배포되므로, 문제가 된 커밋도 되돌려야 함
- 접속 코드 확인: `grep AUTH_ACCESS_CODES .env`

## 서버를 새로 구성할 때

1. `~/Desktop/docker/tmate/`를 만들고(권한 700) `deploy/tmate-deploy.sh`를 복사한 뒤 `chmod 700`
2. 배포 키 등록
3. Secrets 등록 후 `Run workflow` 실행
4. [Nginx Proxy Manager에 주소 등록](03_nginx-proxy-manager.md#현재-운영-서버에-api-주소-등록)

`tmate-deploy.sh`를 고쳐도 서버에는 자동으로 반영되지 않습니다. 배포 키로 서버 스크립트를 바꿀 수 없게 한 것이므로 직접 복사합니다.

### 배포 키

```
ssh-keygen -t ed25519 -N '' -C tmate-deploy -f tmate-deploy
```

서버의 `~/.ssh/authorized_keys`에 아래 한 줄을 추가합니다. 이 키로는 배포 스크립트만 실행할 수 있고 셸, 포트 전달, 다른 명령은 막힙니다.

```
restrict,command="/home/사용자/Desktop/docker/tmate/tmate-deploy.sh ssh" ssh-ed25519 AAAA... tmate-deploy
```

비밀 키는 `gh secret set DEPLOY_SSH_KEY --env production < tmate-deploy`로 등록하고 바로 지웁니다. 키를 바꿀 때는 같은 방법으로 새로 만들고 이전 줄을 지웁니다.
