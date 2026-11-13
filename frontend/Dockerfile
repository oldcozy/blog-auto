FROM node:24-alpine AS base
WORKDIR /app
# 컨테이너 안에서는 백엔드를 서비스 이름으로 찾는다 (빌드 시점에 반영됨)
ENV NEXT_TELEMETRY_DISABLED=1 \
    BACKEND_URL=http://backend:8000
COPY package.json package-lock.json ./
RUN npm ci

# 개발용: 소스는 compose가 폴더째 연결한다
FROM base AS dev
COPY . .
EXPOSE 3000
CMD ["npm", "run", "dev"]

# 서버용
FROM base AS prod
COPY . .
RUN npm run build
EXPOSE 3000
CMD ["npm", "run", "start"]
