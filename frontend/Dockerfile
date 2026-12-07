# Production image: the app is an SPA (ssr: false), so it's served as static files.
FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# NOTE: runtimeConfig.public is baked in at build time for a static SPA.
ARG NUXT_API_BASE=/
ENV NUXT_API_BASE=$NUXT_API_BASE
RUN npm run generate

FROM nginxinc/nginx-unprivileged:1.31-alpine
COPY --from=build /app/.output/public /usr/share/nginx/html
# SPA fallback: unknown paths serve index.html
RUN printf 'server {\n  listen 8080;\n  root /usr/share/nginx/html;\n  location / { try_files $uri $uri/index.html /index.html; }\n}\n' \
    > /etc/nginx/conf.d/default.conf
EXPOSE 8080
