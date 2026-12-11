# Autonomous navigation agent

The provider receives the original request, a compact effective-constraint
snapshot, tool definitions and a bounded history of complete tool exchanges.
The model selects tools and strategies. The runner executes calls in batch
order, returns structured responses using the corresponding call IDs, and
enforces the terminal conditions. Each request owns its state, attempt
counter, candidate registry, proof and ranked-route cache.

```mermaid
flowchart LR
    R[Request and effective scene] --> A[Agent runner]
    A --> P[Tool-calling provider]
    P --> A
    A --> T[Typed navigation tools]
    T --> G[Deterministic planning, validation and proofs]
    G --> T
    T --> A
    A --> O[Deterministic result assembly]
    A --> E[Structured event sink]
```

| Tool | Arguments | Effect |
| --- | --- | --- |
| `inspect_scene` | None | Return bounds, obstacle count and up to 12 obstacle boxes. |
| `inspect_constraints` | None | Return effective endpoints, limits, preference and revision. |
| `update_constraints` | Any subset of endpoints, altitude, distance, clearance, preference and obstacle case | Apply the entire validated patch atomically, keeping omitted fields. |
| `load_obstacles` | `case_id` | Replace obstacles only. |
| `generate_routes` | `strategy` | Run direct, visibility, grid, diverse or clearance planning. Validate every candidate. |
| `validate_route` | `candidate_id` | Recheck an existing generated candidate against current constraints. |
| `check_infeasibility` | None | Run the deterministic proof engine. |
| `get_valid_routes` | None | Return compact ranked metrics from the bounded route pool. |
| `finalize_result` | None | Request a result after a proof, three distinct routes, or all 12 planning attempts. |

For obstacle replacement, the caller supplies the original scene directory.
Only ASCII case identifiers are accepted. Files are opened relative to that
directory, must be regular files and cannot be symlinks. Replacing an
obstacle set never adopts the replacement file's bounds, endpoints or limits.
Geometry-affecting changes discard old candidate IDs, accepted routes and
proofs. Preference-only changes retain and revalidate routes before ranking
them again. The model interprets which fields the user explicitly requested.
Local tool validation enforces field types, ranges and patch semantics.

## Runtime boundaries

Each generator invocation counts once, including invocations that fail
transiently. Invalid routes are ordinary planning feedback. A transient tool
failure earns up to three retries with delays of 0.1, 0.2 and 0.4 seconds,
subject to remaining planning attempts for a generator. Provider retries use
a separate limit of two by default. The default agent turn cap is 24, with at
most 16 calls per provider response and the last six turns retained in
context. At the turn cap, the runner returns a result if it has a valid
terminal state. An incomplete search below 12 attempts ends with
`LLM_FAILURE`. `partial` and `not_found` require all 12 attempts, and
`infeasible` requires a mathematical proof.

Provider failures use fixed, sanitized codes. The event sink receives only
structured fields selected by the application, including timings, strategy
names, counts and outcome codes. It receives neither raw model arguments
nor request text. The returned result includes the original request verbatim
as required, so callers should treat result payloads according to the
sensitivity of the request. The runner keeps assistant tool calls and drops
free-text assistant output. The [Phase 4 CLI](PHASE_4.md) persists these events as JSONL.

The result reports metric values rounded to three decimals. For an
obstacle-free route, clearance is infinite internally and represented in JSON
by the largest finite Python float. The explanation describes it as
unbounded. The Phase 3 interface expects a parsed scene and returns the
assembled result and effective scene. Phase 4 handles malformed scene files,
durable session state and one JSON output per invocation.

## Provider configuration

Set the environment variables in the shell or through the deployment
environment. `.env.example` lists them. The Phase 3 Python API does not auto-load dotenv files. The Phase 4 CLI does.

| Variable | Value |
| --- | --- |
| `LLM_PROVIDER` | `openai` or `ollama`. Python tests can inject a scripted `mock`. |
| `LLM_MODEL` | Name of a tool-capable model on the selected endpoint. Required for HTTP providers. |
| `LLM_BASE_URL` | Base API URL. Defaults to `https://api.openai.com/v1` or `http://localhost:11434/v1`. |
| `LLM_API_KEY` | Credential for hosted endpoints when required. Leave empty for local Ollama. |
| `LLM_TIMEOUT` | Timeout in seconds, defaults to 30. Accepted range is greater than 0 through 120. |

Both adapters use native function calls via Chat Completions. Tool arguments
are strictly validated locally so backends can support optional patch
fields without requiring provider-specific schema enforcement. The adapter
refuses redirects, caps response bytes and normalizes malformed or legacy
tool-call responses. It requires a Chat Completions backend that emits
function tool IDs and JSON argument strings. See [OpenAI function
calling](https://developers.openai.com/api/docs/guides/function-calling) and
[Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility).

```python
from pathlib import Path

from nav_agent.agent.provider import build_provider
from nav_agent.agent.runner import NavigationAgent
from nav_agent.agent.state import DirectoryObstacles
from nav_agent.scene_input import load_scene

path = Path("datasets/case_a.json")
agent = NavigationAgent(build_provider())
run = agent.run(
    "Find three routes and recommend the shortest.",
    load_scene(path),
    obstacle_loader=DirectoryObstacles(path.parent),
)
```

No hosted model or local Ollama was configured for the Phase 3 verification.
HTTP request and response handling was tested with injected transport
fixtures and a loopback HTTP server, including redirect refusal. Mock runs
exercise production tool execution and result assembly with scripted
decisions. They do not measure a live model's language understanding.

## Verification

```sh
python3 -m unittest discover -s tests -q
```

The suite runs offline with the standard library. If `jsonschema` is
installed, the agent integration tests also validate every assembled result
against the supplied Draft 2020-12 schema. Phase 3 verification ran the full
55 tests with that check enabled and also passed without the optional
dependency. Existing geometry and planning modules were unchanged.
The same synthetic planner benchmark reported matching search work at
1, 10, 50 and 100 obstacles. Diverse planner medians were 8.03, 57.60, 130.35
and 193.76 ms on the verification run.

| Mock request | Status | Attempts | Length / clearance of rank 1 (m) |
| --- | --- | ---: | --- |
| A, shortest | ok | 2 | 10.071 / 0.500 |
| A session with B obstacles and a 4 m altitude cap | ok | 1 | 10.071 / 0.500 |
| Same session, greatest clearance | ok | 2 | 18.000 / 3.000 |
| Independent C | infeasible | 0 | — |

Both B requests reuse the effective scene from the prior call. The [Phase 4 CLI](PHASE_4.md) persists the session across processes.

Excerpt from the Case A mock execution, with only selected events shown.

```jsonl
{"event":"planning_budget_changed","request_id":"70d437d647a742d9aef0e1c9ab46a6b0","elapsed_ms":0.084,"attempts":1,"remaining":11,"strategy":"direct"}
{"event":"candidate_rejected","request_id":"70d437d647a742d9aef0e1c9ab46a6b0","elapsed_ms":0.152,"candidate_id":"C1_1","valid":false,"failed_checks":["obstacle_clearance"],"metrics":{"length_m":8.0,"min_clearance_m":0.0}}
{"event":"planning_budget_changed","request_id":"70d437d647a742d9aef0e1c9ab46a6b0","elapsed_ms":0.217,"attempts":2,"remaining":10,"strategy":"diverse"}
{"event":"finalized","request_id":"70d437d647a742d9aef0e1c9ab46a6b0","elapsed_ms":158.834,"status":"ok","attempts":2,"turns":3,"provider_calls":3,"tool_calls":3,"retries":0,"error_code":null}
```
