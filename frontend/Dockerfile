# Build context is the repo root (the Interview tab bundles docs/interview/*.md).

# 1) Build the static app with Node.
FROM node:22-alpine AS build
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
COPY docs/interview /src/docs/interview
RUN npm run build

# 2) Serve it with Caddy (also the HTTPS reverse proxy for the API).
FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/frontend/dist /srv
