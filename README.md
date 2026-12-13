# Navigator AI · Autonomous 3D Navigation

The agent plans routes through bounded 3D scenes. A tool-capable model chooses
actions, and deterministic code checks each segment, computes metrics, and
ranks up to three distinct routes.

![Navigator AI showing recorded Case A with validated routes around an obstacle](frontend/screenshots/1440x900.png)

[1920 px desktop](frontend/screenshots/1920x1080.png) ·
[768 px tablet](frontend/screenshots/768x1024.png) ·
[390 px mobile](frontend/screenshots/390x844.png)

## Install and configure

Python 3.11 or later on macOS or Linux.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
chmod 600 .env
```

Recorded replay and the offline suite require no API key. For live use, set
the provider settings in `.env` or the process environment. The CLI
loads the working directory's `.env` as data. Explicit `LLM_*` process
variables override values in the file. The loader does not run shell syntax,
expand variables, or consult legacy variables such as `OPENAI_API_KEY`.

| Provider | Configuration |
| --- | --- |
| Gemini | Set `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-3.8-flash`, and a Google API key in `LLM_API_KEY`. The default base URL is Google's OpenAI-compatible endpoint. The previous `openai` selector with the Google URL still works. |
| OpenAI-compatible | Set `LLM_PROVIDER=openai`, a tool-capable `LLM_MODEL`, and an API key where required. Set `LLM_BASE_URL` for a compatible custom endpoint. |
| Ollama | Set `LLM_PROVIDER=ollama` and a locally installed tool-capable `LLM_MODEL`. The default base URL is `http://localhost:11434/v1`. |
| Offline mock | Set `LLM_PROVIDER=mock` and point `LLM_MOCK_SCRIPT` at a JSON script of tool-call batches. |

For Gemini, `LLM_REASONING_EFFORT=low` sends Google's compatible low reasoning
setting. Reasoning effort is sent on the official Google endpoint for
recognized Gemini thinking models and on the official OpenAI endpoint for
recognized reasoning-model families. Ollama and custom compatible endpoints
use their own defaults. `LLM_TIMEOUT` caps the per-request socket timeout in
seconds and accepts values above zero through 120. Set `LLM_REQUESTS_PER_MINUTE=4` for at most four generation calls
per rolling minute, with at least 15 seconds between starts, including
retries. Each CLI process owns its limiter. Leave at least 15 seconds
between sequential CLI processes and avoid overlapping runs for the same
project when operating under this cap. Gemini thought signatures
are replayed on their original tool calls and stay out of logs.
[Google provider compatibility](https://ai.google.dev/gemini-api/docs/openai) ·
[OpenAI Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

## Run

```sh
python run.py --scene datasets/case_a.json --request "Find three routes and recommend the shortest." --out result.json
```

Add `--session session.json` to carry effective constraints across processes.
Keep passing the original scene path. Result files are checked against the
supplied Draft 2020-12 schema and atomically replaced. The command returns
0 whenever it writes a compliant result, including an `error` result, and
nonzero when it cannot write one. Structured events append to
`logs/agent.jsonl` from the working directory.

## Architecture

```mermaid
flowchart LR
    Browser[Browser dashboard] --> Web[Loopback Python HTTP server]
    Web -->|Recorded or mock replay| Evidence[Saved results and JSONL traces]
    Web -->|Opt-in live mission| CLI[run.py subprocess]
    Terminal[Terminal] --> CLI
    CLI --> Agent[Tool-calling agent]
    Agent <-->|Native tool calls and responses| Model[Configured provider]
    Agent --> Geometry[Deterministic planning, validation and ranking]
    CLI <-->|Opt-in versioned state| Session[Session JSON with file lock]
    CLI --> Output[Schema-checked result and JSONL events]
```

The browser renders backend geometry and metrics. The agent selects tools,
and the deterministic backend owns route generation, validation and ranking.
The web worker serializes mission submissions and polls only its own job
events. The terminal CLI remains the assignment entry point.

## Verify offline

```sh
python -m unittest discover -s tests -v
python scripts/mock_workflows.py --out-dir /tmp/navigation-mock
cat logs/live_phase5.jsonl logs/live_phase5_flash_lite.jsonl > /tmp/navigation-live.jsonl
python scripts/verify_live.py --trace /tmp/navigation-live.jsonl
```

The mock script runs four independent CLI processes, sharing one session
for the first three requests. Its outputs are visibly labeled as offline.
The independent verifier uses the supplied schema and recomputes geometry,
diversity, rank and C's proof from the saved artifacts.

See [Phase 4](docs/PHASE_4.md) for the session format, error and rollback
semantics, logging, ranking audit, and commands prepared for the live
submission runs. See [the planner design](docs/PHASE_2.md) and
[agent design](docs/PHASE_3.md) for algorithms, measured scaling, and limits.

## Verified live results and performance

| Workflow | Status | Routes | Rank 1 length / clearance | Recorded end-to-end | Provider HTTP | Planner tools |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| A, shortest | ok | 3 | 10.071 m / 0.500 m | 39.563 s | 39.412 s | 44.815 ms |
| B, obstacle and altitude update | ok | 3 | 10.071 m / 0.500 m | 19.724 s | 19.522 s | 84.566 ms |
| B, greatest clearance | ok | 3 | 18.000 m / 3.000 m | 96.912 s | 29.453 s | 65.881 ms |
| C, independent | infeasible | 0 | — | 78.009 s | 14.428 s | 211.526 ms |

A and B used Gemini 3.8 Flash. B clearance and C used Gemini 3.5 Flash-Lite,
with recorded throttle waits of 67.317 s and 63.350 s. These numbers describe
the saved executions. Current latency depends on provider and pacing.
The [Phase 5 report](docs/PHASE_5.md) links the timestamps, token counts,
and earlier provider failures.

## Navigator AI workspace

Run the local frontend from the repository root.

```sh
python scripts/serve_frontend.py
```

Open `http://127.0.0.1:8765`. Recorded mode reads the four completed live
results and their captured execution traces. Mock mode can replay the offline
fixtures or run the selected workflow through the offline CLI. Both modes
run without an API key.
The viewport supports drag-to-orbit, wheel zoom, selectable route legends,
and waypoint inspection. Focus the viewport and use arrows to orbit,
`1`–`3` for camera presets, or `F` for fullscreen.

To use the configured provider, stop the previous workspace with Ctrl+C
and start `python scripts/serve_frontend.py --enable-live`. Each live mission
uses the production CLI with isolated output and incremental execution events.
The worker observes configured request spacing between missions. If port 8765 is occupied
by another service, add `--port 8766` and open the URL printed by the server.
The live workspace keeps one temporary session per browser tab and base
dataset until the server stops. Keep the same base dataset selected for
follow-up requests. Recorded and mock replays leave those sessions alone.
The amber clearance overlay shows a horizontal slice at each obstacle's
mid-height. Deterministic 3D validation continues to govern route validity.

## Assumptions and limits

The drone is a point and obstacles are axis-aligned boxes. Geometry and
ranking use metre units and full computed precision. Only reported metrics
are rounded. An obstacle-free scene uses a finite JSON clearance sentinel.
Planner search is bounded, and an infeasibility result requires a certificate.
Exact sample-based diversity checks can dominate runtime on very long paths.

## Docker and Render

One container serves the dashboard and its API on the same origin. The
existing CLI runs independently inside the same Python image. The server
defaults to `127.0.0.1:8765` locally. The container binds `0.0.0.0`, defaults
to port `10000`, and honors Render's `PORT`. `GET /healthz` checks the
bundled assets and works without a provider or API key.

```sh
docker build -t navigator-ai:phase8 .
docker run --rm --name navigator-ai --log-opt max-size=10m --log-opt max-file=3 \
  -p 127.0.0.1:10000:10000 navigator-ai:phase8
# In another terminal
curl --fail http://localhost:10000/healthz
docker run --rm --workdir /tmp navigator-ai:phase8 \
  python /app/scripts/mock_workflows.py --out-dir /tmp/mock
```

Open `http://localhost:10000`. Recorded Live Results is the default and
includes all four mandatory workflows. Offline Mock can run the same
curated scenarios with a bounded worker and no quota usage. Hosted live
execution defaults to off. Opting in requires HTTPS, a server-side
password and a provider generation limit. Browser sessions and limits
apply to a single process and reset on restart.

When the browser-facing Docker port or hostname differs from the internal
listener, set `NAV_PUBLIC_ORIGIN` to the exact URL used in the browser.
For example, use `NAV_PUBLIC_ORIGIN=http://127.0.0.1:8766` with
`-p 127.0.0.1:8766:8765` and `PORT=8765`.

After redistribution clearance and deployment approval, create a Render
Docker web service from the approved branch.
Use the repo-root Dockerfile, set `HOST=0.0.0.0` and `NAV_ENABLE_LIVE=0`,
and configure `/healthz` as the health check. Render provides `PORT` and
`RENDER_EXTERNAL_URL`. Keep auto-deploy off. See the
[Phase 8 report](docs/PHASE_8.md) for exact steps, local Docker verification
results, and optional protected live configuration.

## Release roadmap

[Phase 7](docs/IMPLEMENTATION_PLAN.md#phase-7--compliance-and-release-audit)
records the completed compliance and security audit, 86 offline tests,
updated browser screenshots and clean installation. [Phase 8](docs/PHASE_8.md)
records successful local Docker verification and the hosted controls.
[Phase 9](docs/IMPLEMENTATION_PLAN.md#phase-9--final-packaging-and-submission)
covers deployed URL verification, final ZIP preparation and submission.
