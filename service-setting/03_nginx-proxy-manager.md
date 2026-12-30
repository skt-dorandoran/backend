# nginx-proxy-manager 세팅

## 목적

Docker Compose 기반 Nginx Proxy Manager를 이용한 리버스 프록시 및 HTTPS 운영 환경 구축

## 현재 운영 서버에 API 주소 등록
이미 실행 중인 Nginx Proxy Manager에 주소만 추가합니다. 와일드카드 인증서(`*.rigizer.duckdns.org`)와 DNS가 준비되어 있어 새로 발급할 것은 없습니다.

- `Hosts` - `Proxy Hosts` - `Add Proxy Host` 버튼 클릭
- Details 탭
  - Domain Names: `tmate.rigizer.duckdns.org`
  - Scheme: `http`
  - Forward Hostname / IP: `tmate-api` (컨테이너 이름)
  - Forward Port: `8000`
  - Websockets Support: `활성화`
  - Block Common Exploits: `비활성화`
- SSL 탭
  - SSL Certificate: `*.rigizer.duckdns.org`
  - Force SSL, HTTP/2 Support: `활성화`
- Advanced 탭: 말이 없는 동안 실시간 음성 인식 연결이 끊기지 않도록 시간 제한을 늘림 (기본 90초)
  ```
  proxy_read_timeout 3600s;
  proxy_send_timeout 3600s;
  ```
- 확인: `https://tmate.rigizer.duckdns.org/`에서 문구가 나오면 정상

## 현재 운영 서버에 시그널링 주소 등록
API와 같은 방법으로 하나 더 추가합니다. 기존 API 항목의 `Custom locations`로 합치지 않습니다. 이 방식은 시그널링 컨테이너의 IP가 배포로 바뀌어도 이전 IP로 연결하고, 컨테이너가 없으면 Nginx 설정 전체가 오류가 납니다.

- Details 탭
  - Domain Names: `tmate-ws.rigizer.duckdns.org`
  - Scheme: `http`
  - Forward Hostname / IP: `tmate-signaling`
  - Forward Port: `8080`
  - Websockets Support: `활성화`
  - Block Common Exploits: `비활성화`
- SSL 탭
  - SSL Certificate: `*.rigizer.duckdns.org`
  - Force SSL, HTTP/2 Support: `활성화`
- Advanced 탭: 비워 둠 (서버가 30초마다 신호를 보내 연결이 유지됨)
- 확인: `https://tmate-ws.rigizer.duckdns.org/health`에서 `ok`가 나오면 정상

TURN 서버는 HTTP가 아니므로 등록하지 않습니다. 공유기에서 포트를 엽니다. ([TURN 서버 문서](05_turn.md))

아래는 Nginx Proxy Manager를 처음 설치할 때의 기록입니다. `dorandoran.dev`는 종료한 이전 서버의 주소입니다.

## docker-compose를 이용한 npm 설치
- mariadb를 이용하여 npm이 사용할 데이터베이스 구성
- mariadb가 실행된 후, npm이 실행될 수 있도록 `depends_on` 설정
  - 파일 생성 후 `docker-compose-static.yml` 이름으로 해당 내용 저장
  - DB 비밀번호는 같은 폴더의 `.env`에 `NPM_DB_PASSWORD`, `NPM_DB_ROOT_PASSWORD`로 지정 (DB를 처음 만들 때만 적용됨)
  ```
  services:
    npm:
      image: 'jc21/nginx-proxy-manager:latest'
      container_name: npm
      ports:
        - '80:80'
        - '443:443'
        - '8088:81'
      environment:
        TZ: Asia/Seoul
        DB_MYSQL_HOST: "npmdb"
        DB_MYSQL_PORT: 3306
        DB_MYSQL_USER: "npmuser"
        DB_MYSQL_PASSWORD: "${NPM_DB_PASSWORD}"
        DB_MYSQL_NAME: "npm"
      volumes:
        - ./npm/data:/data
        - /etc/letsencrypt:/etc/letsencrypt
      restart: unless-stopped
      depends_on:
        - npmdb
    
    npmdb:
      image: mariadb
      container_name: npmdb
      environment:
        MYSQL_ROOT_PASSWORD: '${NPM_DB_ROOT_PASSWORD}'
        MYSQL_DATABASE: 'npm'
        MYSQL_USER: 'npmuser'
        MYSQL_PASSWORD: '${NPM_DB_PASSWORD}'
        TZ: Asia/Seoul
      volumes:
        - ./npmdb/data/mysql:/var/lib/mysql
      restart: unless-stopped

  networks:
    default:
      name: dorandoran
  ```
- `docker-compose-static.yml` 실행
  - 백그라운드로 실행해야 하기 때문에, 반드시 데몬 옵션(`-d`)을 붙여 실행
  ```
  docker-compose -f docker-compose-static.yml up -d
  ```
- AWS Lightsail의 웹 콘솔에서 8088포트에 대한 아웃바운드 권한 개방(또는 관리자에게 요청)
  - 네트워킹 탭의 IPv4 방화벽, TCP/8088포트 규칙 생성

## nginx-proxy-manager 계정 설정
- Chrome 브라우저를 이용하여 `http://dorandoran.dev:8088/` 페이지로 이동(반드시 `http`여야 함)
- 새로운 관리자 계정 생성
  - Full Name: 관리자 이름 (영어로 충분)
  - Email address: 사용할 아이디 (이메일 형식)
  - New Password: 사용할 비밀번호
  - 이후 로그인 부터는 `Email address`와 `Password`를 이용하여 계정 접속

## 와일드카드 도메인에 대한 SSL 인증서 생성
- `Certificates` 버튼 클릭
- `Add Certificate` 버튼 클릭
- `Let's Encrypt via DNS` 버튼 클릭
- Domain Names에 다음 도메인 입력
  - `*.dorandoran.dev`
  - `dorandoran.dev`
- DNS Provider에서 `CloudFlare` 선택
- `Credentials File Content` 에서 다음 내용 편집
  - 기존 내용 중 `your-token`를 지우고, `=` 다음에 해당 내용 입력
    - `cloudflare.com`에 접속 후, `token` 옆에 있는 36자리의 토큰을 복사하여 사용
    - 토큰은 DNS 호스팅 사이트에서 발급
- `Save` 버튼 클릭. 로딩 대기. (SSL 인증서 발급)
  - `Internal Error` 발생 시, SSL 인증서 발급이 실패한 것이므로 재시도
- 정상적인 SSL 발급이 된다면, `Success. Certificate has been saved` 라는 문구가 우측 상단에 잠시동안 메시지가 뜨고 사라짐
- 이후부터, npm(nginx proxy manager)이 SSL 인증서를 자동으로 갱신

## Nginx Proxy Manager에 SSL 인증서 부여
- `Hosts` - `Proxy Hosts` 버튼 클릭
- `Add Proxy Host` 버튼 클릭
- 다음 정보 입력
  - Domain Names에 `npm.dorandoran.dev` 입력
  - Forward Hostname / IP에 `npm` 입력 (npm의 컨테이너 이름)
    - docker는 아이피 혹은 컨테이너 이름으로 통신할 수 있다
  - Forward Port에 `81` 입력 (컨테이너의 내부 통신 포트)
  - Websockets Support의 버튼을 `활성화`
  - SSL 탭에 들어가, SSL Certificate을 None 대신 `*dorandoran.dev, dorandoran.dev`로 설정.
  - 이후, `Save` 버튼 클릭
  - AWS Lightsail의 웹 콘솔에서 443포트에 대한 아웃바운드 권한 개방(또는 관리자에게 요청)
    - 네트워킹 탭의 IPv4 방화벽, TCP/443포트 규칙 생성 (HTTPS)
  - 해당 세팅 이후부터, npm에 접속하기 위해 `https://npm.dorandoran.dev` 주소로 접속

## drdr-backend에 SSL 인증서 부여
- `Hosts` - `Proxy Hosts` 버튼 클릭
- `Add Proxy Host` 버튼 클릭
- 다음 정보 입력
  - Domain Names에 `dorandoran.dev` 입력
  - Forward Hostname / IP에 `drdr-backend` 입력 (drdsr-backend의 컨테이너 이름)
    - docker는 아이피 혹은 컨테이너 이름으로 통신할 수 있다
  - Forward Port에 `8000` 입력 (컨테이너의 내부 통신 포트)
  - Websockets Support의 버튼을 `활성화`
  - SSL 탭에 들어가, SSL Certificate을 None 대신 `*dorandoran.dev, dorandoran.dev`로 설정.
  - 이후, `Save` 버튼 클릭
  - 해당 세팅 이후부터, drdr-backend에 접속하기 위해 `https://dorandoran.dev` 주소로 접속(반드시 `https`여야 함)
  - 해당 세팅 이후부터, 기존의 8088포트는 닫아도 됨
