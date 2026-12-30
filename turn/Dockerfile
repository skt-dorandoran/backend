FROM coturn/coturn:4.19.2-r0-alpine

# 1024 아래 포트를 쓰지 않으므로 파일에 붙은 권한(cap_net_bind_service)을 없앤다.
# 그대로 두면 모든 권한을 뺀 컨테이너(--cap-drop ALL)에서 실행되지 않는다.
USER root
RUN cp /usr/bin/turnserver /tmp/turnserver && mv /tmp/turnserver /usr/bin/turnserver
USER nobody:nogroup

COPY turnserver.conf /etc/coturn/turnserver.conf
COPY entrypoint.sh /usr/local/bin/entrypoint.sh

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD turnutils_stunclient -p 3478 "$(hostname -i | awk '{ print $1 }')" >/dev/null

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD []
