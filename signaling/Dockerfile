FROM node:26.15.1-alpine

ENV NODE_ENV=production

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force

COPY server.js server.test.js ./

RUN adduser -D -H -u 10001 app
USER app

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/health"]

# npm을 거치지 않아야 종료 신호를 바로 받는다.
CMD ["node", "server.js"]
