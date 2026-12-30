# Docker / Ubuntu Deployment Design

## Goal
Run ADAdminTool on an Ubuntu server using Docker Compose, while keeping the
existing Windows single-file EXE working.

## Runtime
- App runs under Gunicorn (`1 worker`, `gthread`, multiple threads) on port
  `8080` inside the container. One worker is required because sessions, rate
  limits, and group cache live in process memory.
- Runtime data lives in `/data` (`config.json`, `admins.db`,
  `ad_service.json`), mounted from host `./data`.
- `ADADMIN_DATA_DIR` overrides the data directory.
- `ADADMIN_CONTAINER=1` enables container mode:
  - HTTP listen port is always `8080`; host port is set by Compose mapping.
  - `/healthz` returns `200 {"ok": true}` without authentication.
  - `/setup` and `/setup/done` allow non-localhost clients while
    unconfigured when `ADADMIN_SETUP_ALLOW_REMOTE=1`; once configured,
    `/setup` stays `403`.
  - Setup redirects to relative `/setup/done`.
  - Background AD service-account bind probe starts with the app.
- Local/EXE mode keeps localhost-only setup, rebind behavior, and startup
  probe unchanged.

## Service-account encryption
- Windows: Windows DPAPI `CurrentUser` (existing behavior), now with an
  internal magic prefix and legacy un-prefixed DPAPI blob compatibility.
- Linux/Docker: Fernet (`cryptography`) with key from
  `ADADMIN_SERVICE_KEY` or a key file (`ADADMIN_SERVICE_KEY_FILE`, default
  `data_dir/ad_service.key`). Docker passes the key from Compose secret
  `/run/secrets/ad_service_key` through the entrypoint.
- `ad_service.json` gains `"scheme": "dpapi" | "fernet"` metadata.
- DPAPI files cannot be decrypted on Linux; users re-enter the service
  account once in Settings. No plaintext fallback.

## Docker assets
- `Dockerfile` (python:3.12-slim, non-root app user after entrypoint setup).
- `docker-entrypoint.sh`: install internal CA certs from mounted `certs/`,
  chown `/data`, load secret key, drop privileges via `setpriv`.
- `docker-compose.yml`: service `app`, host port from `ADADMIN_HTTP_PORT`
  (default 8080), data/certs bind mounts, Compose secret key, healthcheck.
- `.dockerignore`, `.env.example`, tracked empty `data/`, `secrets/`, `certs/`
  directories, `.gitignore` entries for runtime data/keys.
- `requirements.txt` adds `gunicorn` and `cryptography`.

## Migration
Copy Windows `dist/admins.db` and `dist/config.json` into `./data`; create
`./secrets/ad_service.key`; optionally add internal CA `.crt` to `./certs`;
`docker compose up -d --build`; open `/setup` if fresh or login then Settings
to re-enter the service account if migrating.
