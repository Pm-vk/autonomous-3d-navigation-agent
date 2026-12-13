# Phase 8 — Docker and Render preparation

## Architecture

One Python 3.13 slim image installs the CLI's declared dependencies before
copying application files. A single HTTP server serves the static dashboard,
recorded and mock APIs, and the health endpoint. Both mock and optional live
missions invoke the existing `run.py` with isolated temporary files. The
image declares UID and GID 10001. Runtime assets are readable by that user,
including when the original local files were mode 600.

```mermaid
flowchart LR
    Browser -->|Same origin| Server[Python HTTP server]
    Render -->|GET /healthz| Server
    Server --> Files[Bundled dashboard and recorded artifacts]
    Server --> CLI[Navigation CLI subprocess]
    CLI --> Temp[Private temporary workspace]
    CLI -->|Protected live only| Provider[Configured provider]
```

## Settings

| Variable | Value and purpose |
| --- | --- |
| `HOST` | Local default `127.0.0.1`. The image and Render use `0.0.0.0`. |
| `PORT` | Local default `8765`. The image defaults to `10000`. Render supplies its assigned port. |
| `RENDER_EXTERNAL_URL` | Render supplies the canonical public origin. |
| `NAV_PUBLIC_ORIGIN` | Optional canonical origin override, including the port if applicable. For a local Docker run without the override, open `http://localhost:10000`. |
| `NAV_ENABLE_LIVE` | Defaults to `0` for hosted demos. Use `1` only for an explicitly protected instance. |
| `NAV_LIVE_PASSWORD` | For hosted live only, use a strong password of at least 16 characters. Basic auth uses username `navigator` and protects the whole site except health. |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` | For hosted live, set the provider, exact model and server-side API key where required. Leave them unset for public demos. |
| `LLM_REQUESTS_PER_MINUTE` | Hosted live must set an integer from 1 to 4. Retries count and provider cooldown instructions are respected. |
| `LLM_TIMEOUT`, `LLM_REASONING_EFFORT`, `LLM_BASE_URL` | Optional provider settings. The server still enforces its own live execution deadline. |

Local live development continues to use `--enable-live` with the local
`.env`. Hosted live requires a configured HTTPS origin, protection secret,
valid provider configuration, and supported request limit. Missing or
invalid configuration keeps generation disabled. With hosted live enabled,
distribute the site password only to authorized users.

## Production controls

| Surface | Control |
| --- | --- |
| HTTP input | 16 concurrent connections, request read timeouts, and a 5-second total deadline for a live body. Live JSON bodies are limited to 8 KiB and commands to 4,000 characters. Public mock accepts only bodyless requests for four named workflows. |
| Host and Origin | Exact Host allowlist and same-origin POST checks. Forwarded headers are ignored. Health can respond to infrastructure probes with independent Host headers. |
| Files and sessions | Fixed mappings serve frontend, scene and replay files. Live IDs must be 32 lower-case hex characters. Files live in a private temporary tree, with up to 32 isolated browser sessions per process and separate state for each base scene. |
| Work execution | At most one public mock subprocess at a time, with a 12-second timeout. Hosted live admits one worker at a time, up to 16 missions per process, with a 180-second mission timeout and pacing across missions. Shutdown interrupts live cooldown and terminates the live child. |
| Credentials | The dashboard receives model metadata and safe execution events. Request paths, headers and CLI stdout/stderr are omitted from access logs. Mock runs in a minimal environment. The Basic auth secret stays out of CLI subprocesses. |
| Logging | Live workspace JSONL rotates at the next mission after reaching 2 MiB and retains one preceding file. Use bounded Docker stdout logging locally. Render controls stdout retention on its platform. |

Limits and state are instance-local and reset on restart. Hosted workspaces
are ephemeral. The service has no durable session storage or distributed
rate limiting. A sustained flood can still degrade service because
connection and job bounds constrain resource use rather than guaranteeing
availability. The base-image tag and dependency ranges can resolve to
newer releases on a subsequent build.

## Local verification

Build and run with the commands in the
[README](../README.md#docker-and-render). Then run these checks.

```sh
docker image inspect navigator-ai:phase8 --format '{{.Size}} bytes; user={{.Config.User}}'
docker exec navigator-ai id
docker inspect navigator-ai --format '{{.State.Health.Status}}'
docker history navigator-ai:phase8
docker run --rm navigator-ai:phase8 sh -c 'test ! -e /app/.env && test ! -e /app/.git'
curl -fsS http://localhost:10000/api/config
curl -fsS -X POST -H 'Origin: http://localhost:10000' http://localhost:10000/api/mock/c
curl -sS -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'Origin: http://localhost:10000' http://localhost:10000/api/live
```

Expect UID 10001, healthy status, an infeasible mock Case C, and HTTP 403
for disabled live. Inspect a saved image's layers for secrets and excluded
paths before approving the image. In the browser, open each recorded
workflow, isolate a route, change the camera view, and run a curated mock.

### Results on 13 December 2026

| Check | Actual result |
| --- | --- |
| Recovery and build | Guest ext4 logged I/O errors, an aborted journal and a read-only remount. macOS verified APFS successfully. An approved Docker Desktop restart restored writes. All six previously running workloads returned healthy. The latest guest mount still carries an ext4 error flag. |
| Image | `docker build -t navigator-ai .` succeeded. Docker reported 44,804,477 bytes for the local arm64 image. Runtime UID and GID were both 10001. |
| Image layers | Inspected the image configuration and all 17 layers. No configured credential values or excluded sensitive paths were found. All 10 required packaged datasets, schema, results and traces matched the source bytes. |
| Docker HTTP and origin | With localhost port 8766 forwarded to container port 8765, the health check returned HTTP 200. The dashboard required `NAV_PUBLIC_ORIGIN=http://127.0.0.1:8766` to match the browser URL. Public live POST returned HTTP 403. |
| Chrome against the Docker dashboard | The container served four genuine recordings and four mock replays. Route isolation and camera controls changed the viewport. Running mock Case C invoked the CLI and displayed infeasibility. |
| Independent CLI checks in Docker | Four mock workflows completed. The offline verifier accepted all four genuine results, including Case C's separating wall at x = 5 m. |
| Automated regression suite | 89 passed, including 3 added hosted-mode tests. |
| Artifact preservation | No changes to the original datasets, schema, four live results or two historical JSONL traces. No Gemini requests were sent. |

## Render deployment after approval

1. Verify redistribution permission and obtain deployment approval before
   connecting or publishing the repository.
2. In Render, select **New → Blueprint** and choose the approved repository
   and branch. Use the root `render.yaml`. It defines one Docker web
   service, disables auto-deploy and uses `/healthz`. For manual setup
   instead, select **New → Web Service**, choose **Docker**, use the repository
   root and `./Dockerfile`, disable auto-deploy, and set the health-check
   path to `/healthz`. [Docker services](https://render.com/docs/docker) ·
   [Blueprint specification](https://render.com/docs/blueprint-spec)
3. Keep `HOST=0.0.0.0` and `NAV_ENABLE_LIVE=0`. Leave all provider secrets
   unset. Render populates `RENDER_EXTERNAL_URL` and provides the service
   port. For an approved custom domain, set `NAV_PUBLIC_ORIGIN` to its
   canonical HTTPS URL and use that hostname consistently.
   [Render environment variables](https://render.com/docs/environment-variables)
4. After the approved deployment is healthy, open the canonical HTTPS URL.
   Verify the four recorded selections, 3D controls, mock execution, and
   disabled live mode. Free service cold starts may delay the first load.

## Redistribution gate

Confirm permission to redistribute the supplied datasets and JSON Schema
and the assignment-derived recordings, mock fixtures and traces before
public hosting. The original assignment PDF and example submission are
excluded from the image and still exist in the source repository. Review
the source destination and permissions as well before allowing Render or
any public audience to access it.
