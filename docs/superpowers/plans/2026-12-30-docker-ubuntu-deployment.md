# Docker / Ubuntu Deployment Implementation Plan

Spec: `docs/superpowers/specs/2026-12-30-docker-ubuntu-deployment-design.md`

## Task 1: Runtime config helpers
- Add env data-dir override, `is_container()`, `allow_remote_setup()`.
- Tests: data dir env, flags.

## Task 2: Cross-platform service-account crypto
- Add Fernet key loading (env/file), magic-prefixed DPAPI/Fernet blobs,
  scheme metadata, legacy DPAPI compatibility, clear incompatibility errors.
- Tests: Fernet roundtrip/tamper/missing key, scheme persisted, DPAPI tests
  unchanged.

## Task 3: Container behavior in app
- `/healthz`; container-aware setup allowed/done redirect/port 8080;
  startup probe in container; context `is_container`; template messages and
  readonly port; settings ignores http_port in container.
- Tests: new `tests/test_docker.py` (remote setup flag, configured lockout,
  healthz, port forcing, settings, template strings, probe).

## Task 4: Docker deployment assets
- `Dockerfile`, `docker-entrypoint.sh`, `docker-compose.yml`,
  `.dockerignore`, `.env.example`, tracked empty dirs, `.gitignore`,
  `requirements.txt`.

## Task 5: Documentation and verification
- Update `README.md` (Docker Ubuntu deploy/migration/backup/security).
- Run full pytest, JS check, `docker compose config`, `docker build`, and
  container smoke test (`/healthz`, `/login`, `/setup`, CSS/API).
- Commit feature and docs on branch.
