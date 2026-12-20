FROM node:24-slim

WORKDIR /app

COPY package*.json ./
RUN npm ci --omit=dev

COPY src ./src
COPY ecosystem.config.cjs ./ecosystem.config.cjs

RUN mkdir -p /app/data

EXPOSE 3100

# Strict single-process execution (NO PM2 cluster mode, NO multiple replicas)
CMD ["node", "src/index.js"]
