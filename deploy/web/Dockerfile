# The web UI as static files behind nginx, which also proxies /api and /socket.io to the API, so
# the browser sees one origin (the API has no CORS). Used by the E2E stack
# (deploy/compose.e2e.yaml). Build from the repo root:
#   docker build -f deploy/web/Dockerfile .
# What may enter the build context is listed in Dockerfile.dockerignore beside this file.
FROM node:26.15.0-alpine3.24 AS build
# The version of web/package.json's "packageManager".
RUN npm install --global pnpm@12.21.0
WORKDIR /src/web
COPY web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
# The parts of the contracts that the app imports: generated types, schemas and the demo area.
COPY contracts/geo ../contracts/geo
COPY contracts/openapi ../contracts/openapi
COPY contracts/schemas ../contracts/schemas
COPY contracts/ts ../contracts/ts
COPY web ./
# The type check is CI's web job; the image only bundles.
RUN pnpm exec vite build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine3.24
COPY deploy/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY deploy/web/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /src/web/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --retries=10 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]
# nginx directly: the image's entrypoint scripts edit the config, which is read-only here.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []
