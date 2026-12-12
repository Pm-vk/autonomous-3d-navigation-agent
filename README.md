# Autonomous 3D Navigation AI Agent

The agent plans routes through bounded 3D scenes. A tool-capable model chooses
actions, and deterministic code checks each segment, computes metrics, and
ranks up to three distinct routes.

## Install and configure

Python 3.11 or later on macOS or Linux.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

Set the provider settings in `.env` or the process environment. The CLI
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

```mermaid
flowchart LR
    CLI --> Config[Provider configuration]
    CLI --> Session[Versioned session]
    Config --> Agent[Tool-calling agent]
    Session --> Agent
    Agent --> Tools[Deterministic planning and validation]
    Agent --> Result[Schema check and atomic result file]
    Agent --> Logs[JSONL execution events]
    Result --> Session
```

## Verify offline

```sh
python -m unittest discover -s tests -q
python scripts/mock_workflows.py --out-dir /tmp/navigation-mock
```

The mock script runs four independent CLI processes, sharing one session
for the first three requests. Its outputs are visibly labeled as offline.
See [Phase 4](docs/PHASE_4.md) for the session format, error and rollback
semantics, logging, ranking audit, and commands prepared for the live
submission runs. See [the planner design](docs/PHASE_2.md) and
[agent design](docs/PHASE_3.md) for algorithms, measured scaling, and limits.

## Live submission status

All four mandatory production CLI workflows completed. Case A and the Case B
obstacle/altitude update used Gemini 3.8 Flash. The B clearance request and
independent Case C used Gemini 3.5 Flash-Lite. The
[Phase 5 report](docs/PHASE_5.md) records independent verification,
provider usage, throttling, and both genuine live traces. Earlier provider
errors remain in `results/live/attempts/`.

## Navigator AI workspace

Run the local frontend from the repository root.

```sh
python scripts/serve_frontend.py
```

Open `http://127.0.0.1:8765`. Recorded mode reads the four completed live
results and their captured execution traces. Mock mode replays the separate
offline integration artifacts. Both modes run without an API key.
The viewport supports drag-to-orbit, wheel zoom, selectable route legends,
and waypoint inspection. Focus the viewport and use arrows to orbit,
`1`–`3` for camera presets, or `F` for fullscreen.

To submit a natural-language request to your configured provider, start
the server with `--enable-live`. Each submitted mission invokes the production CLI, with isolated output
and incremental execution logs. Recorded B workflows show the original
shared-session results. Live mode observes the configured request spacing
between missions launched from the same workspace.

Browser captures are in [frontend/screenshots](frontend/screenshots).

For live mode, stop the previous workspace with Ctrl+C and start it again
with `python scripts/serve_frontend.py --enable-live`. If port 8765 is occupied
by another service, add `--port 8766` and open the URL printed by the server.
The live workspace keeps one temporary session per browser tab and base
dataset until the server stops. Keep the same base dataset selected for
follow-up requests. Recorded and mock replays leave those sessions alone.
The amber clearance overlay shows a horizontal slice at each obstacle's
mid-height. Deterministic 3D validation continues to govern route validity.

## Release roadmap

[Phase 7](docs/IMPLEMENTATION_PLAN.md#phase-7--compliance-and-release-audit)
covers assignment compliance, security review, offline tests, documentation
and clean installation. [Phase 8](docs/IMPLEMENTATION_PLAN.md#phase-8--dockerization-and-render-deployment-preparation)
prepares one locally tested Docker image for Render, with recorded mode
by default and protected live execution as an opt-in.
[Phase 9](docs/IMPLEMENTATION_PLAN.md#phase-9--final-packaging-and-submission)
covers deployed URL verification, final ZIP preparation and submission.
