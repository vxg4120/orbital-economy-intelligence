# Orbital Economy Intelligence — API + built SPA in one image.
# The same image serves HTTP traffic and (via `docker compose exec`) runs the
# nightly catalog refresh, since space's ingest deps are already in requirements.txt.
# Build context = repo root. Target arch matches the host (arm64 on Apple Silicon,
# amd64 on the Hetzner CX33 box).

# ---------- stage 1: build the React SPA ----------
FROM node:22-slim AS web
WORKDIR /web
RUN corepack enable && corepack prepare pnpm@10.31.0 --activate
# Install deps against the committed lockfile first for layer caching.
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm run build          # -> /web/dist

# ---------- stage 2: python runtime ----------
FROM python:3.13-slim AS runtime
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1
# psycopg[binary]/numpy ship manylinux wheels (incl. aarch64) — no compiler needed.
COPY requirements.txt ./
RUN pip install -r requirements.txt
# Source needed to SERVE (api, common, identity) and to run the nightly REFRESH
# in the same container (ingest, metrics, quality, db migrations, scripts).
COPY api/ ./api/
COPY common/ ./common/
COPY identity/ ./identity/
COPY ingest/ ./ingest/
COPY metrics/ ./metrics/
COPY quality/ ./quality/
COPY db/ ./db/
COPY scripts/ ./scripts/
COPY pyproject.toml conftest.py ./
# Built SPA — api/main.py mounts it at / when web/dist/index.html exists.
COPY --from=web /web/dist ./web/dist
EXPOSE 8600
# Bring the schema up to this version's before serving it, so a plain `docker compose up -d --build`
# is the whole deploy. When the database cannot be migrated within a minute the site is served
# anyway (a page that needs the new columns fails until it has been, the others work), the log says
# why, and it is tried again every five minutes: what was in the way has usually gone by then.
# --host 0.0.0.0 so the container is reachable from Caddy / other containers.
# A new version stops this one first, and a visitor who is still loading a file would hold that up
# for the ten seconds after which Docker kills it: three have to do.
# The requests are in Caddy's access log, which leaves out the place a visitor asks about
# (deploy/caddy/Caddyfile); a second list here would keep it.
CMD ["sh", "-c", "python scripts/migrate.py --wait 60 || { echo '!! the database was not migrated (see above); serving anyway, trying again every 5 minutes' >&2; while sleep 300; do python scripts/migrate.py --wait 60 && break; done & }; exec uvicorn api.main:app --host 0.0.0.0 --port 8600 --timeout-graceful-shutdown 3 --no-access-log"]
