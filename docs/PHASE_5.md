# Live verification and backend audit

All four mandatory workflows completed through the production CLI and passed
independent verification. A and the B obstacle/altitude request used
`gemini-3.8-flash`. The B clearance request and independent C used
`gemini-3.5-flash-lite`. Earlier quota and rate-limit errors remain in the
[attempt archive](../results/live/attempts). The original A and B results,
trace, and session continuity were preserved. No successful workflow was
rerun.

## Provider configuration and pacing

The authenticated catalog listed `gemini-3.5-flash-lite` with
`generateContent`. Google documents native function calling and thinking
support for that model. The live tool exchanges confirmed compatibility
with `LLM_REASONING_EFFORT=low`. The local `.env` had a display label in
`LLM_MODEL`. Only that line was corrected to the exact catalog ID.
[Google model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)

The original two successful runs used the original model configuration
below. The two remaining runs used the same endpoint with
`LLM_MODEL=gemini-3.5-flash-lite` and `LLM_REQUESTS_PER_MINUTE=4` loaded from
the protected local file. The limiter uses monotonic time and charges each
HTTP attempt, including retries, against a rolling 60-second window. Four
calls per minute spaces starts at least 15 seconds apart. Server
`Retry-After` delays take precedence over shorter local waits. A delay
above the 120-second retry ceiling stops automatic retry when pacing is
configured. Daily quota exhaustion also stops retries. Pace is per
provider instance. The live CLI processes ran sequentially with a
15-second pause between them to preserve spacing across the process boundary.

## Production commands

The PDF's exact filenames take precedence over the proposed names under
`results/live/`. The PDF gives no quoted request for C, so C used the
standard Case A discovery request with no session argument. The shared
session started fresh. These commands show the configuration and arguments
used. B was retried after the initial HTTP 503 responses. C was first
attempted after the initial B failure. After the B retry succeeded, the
clearance request was run after a 65-second pause. The first C retry was held when clearance returned quota exhaustion. Both
remaining workflows later completed with the Flash-Lite configuration.

```sh
export LLM_PROVIDER=gemini LLM_MODEL=gemini-3.8-flash
export LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
export LLM_REASONING_EFFORT=low LLM_TIMEOUT=120
unset LLM_API_KEY LLM_MOCK_SCRIPT OPENAI_API_KEY OPENAI_BASE_URL OPENAI_MODEL
session=results/live/navigation_session.json
python run.py --scene datasets/case_a.json --request 'Find three routes and recommend the shortest.' --out results/result_A.json --session "$session"
python run.py --scene datasets/case_a.json --request 'Use case B obstacles and limit altitude to 4 m.' --out results/result_B.json --session "$session"
python run.py --scene datasets/case_a.json --request 'Now find the route with the greatest clearance among the feasible routes.' --out results/result_B_clearance.json --session "$session"
python run.py --scene datasets/case_c.json --request 'Find three routes and recommend the shortest.' --out results/result_C.json
```

The CLI reads the key from the ignored mode-600 `.env`. To reproduce the
final two executions from the post-B checkpoint, set
`LLM_MODEL=gemini-3.5-flash-lite` and `LLM_REQUESTS_PER_MINUTE=4`, then run
the final two commands with a 15-second pause and verify each JSON status.
A CLI exit code of 0 confirms that a schema-compliant file was written.

## Live measurements

Provider times sum HTTP request latency from structured events, including
failed calls. Planning time sums generator-tool timings, including validation
and candidate-pool work. It excludes the model and later rank inspection.
Total tokens are the provider's reported total and can include tokens beyond
the visible completion. A dash means the provider returned no usage.

| Execution | Status | Total (s) | Provider (s) | Planning (ms) | API calls | Input / output / total tokens | Tool calls | Attempts | Retries | Valid routes | Rank 1 length / clearance (m) |
| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- |
| A | ok | 39.563 | 39.412 | 44.815 | 4 | 4,773 / 54 / 5,006 | 4 | 2 | 0 | 3 | 10.071 / 0.500 |
| B initial | error, HTTP 503 | 5.489 | 5.174 | 0 | 3 | — | 0 | 0 | 2 | 0 | — |
| C independent | error, rate limit | 0.524 | 0.519 | 0 | 1 | — | 0 | 0 | 0 | 0 | — |
| B retry | ok | 19.724 | 19.522 | 84.566 | 6 | 8,151 / 108 / 8,259 | 8 | 2 | 0 | 3 | 10.071 / 0.500 |
| B clearance initial | error, HTTP 503 then quota exhaustion | 2.075 | 1.968 | 0 | 2 | — | 0 | 0 | 1 | 0 | — |

The two Flash-Lite runs measure HTTP latency separately from pacing.

| Execution | Status | Total (s) | HTTP (s) | Throttle (s) | Planning (ms) | API calls | Input / output / total tokens | Tool calls | Attempts | Retries | Valid routes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| B clearance | ok | 96.912 | 29.453 | 67.317 | 65.881 | 7 | 10,638 / 114 / 10,940 | 9 | 2 | 0 | 3 |
| C independent | infeasible | 78.009 | 14.428 | 63.350 | 211.526 | 6 | 6,561 / 82 / 6,751 | 6 | 3 | 0 | 0 |

The [Flash-Lite trace](../logs/live_phase5_flash_lite.jsonl) contains 129
new events. The original trace stayed byte-for-byte unchanged. Neither
trace nor the results and saved session contained the API key or opaque
thought-signature fields.

A and B both used model-selected visibility and diverse strategies. The
[raw live trace](../logs/live_phase5.jsonl) contains 142 events across five
requests, including tool requests and responses, validation outcomes,
constraint changes, retries, and finalization. It is separate from mock
artifacts. The historical B failure is in
[`results/live/attempts/`](../results/live/attempts). Result and session
outputs and the live trace were scanned for the configured key and opaque
thought-signature fields. Neither was found.

## Independent checks and ranking

The [independent verifier](../scripts/verify_live.py) uses rational
segment-to-box minimization separate from the production geometry, recomputes
length and sampled separation from saved coordinates, and checks schema,
status semantics, budgets, ranking, and recommendation. The commands below
verify all four saved outputs and reconcile both captures.

```sh
cat logs/live_phase5.jsonl logs/live_phase5_flash_lite.jsonl > /tmp/navigation-live-combined.jsonl
python scripts/verify_live.py --trace /tmp/navigation-live-combined.jsonl
```

| Result | Ranked lengths (m) | Ranked clearances (m) | Minimum pairwise sampled separation (m) |
| --- | --- | --- | ---: |
| A | 10.071, 10.071, 11.536 | 0.500, 0.500, 0.500 | 1.767781 |
| B | 10.071, 11.536, 11.536 | 0.500, 0.500, 0.500 | 1.764629 |
| B clearance | 18.000, 12.806, 10.722 | 3.000, 1.093, 0.800 | 2.197557 |

All nine serialized routes passed endpoints, bounds, altitude, continuous
clearance, distance, rounded metric, diversity and rank checks. Case C's
live agent selected the infeasibility tool. Its proof was independently
checked at X = 5 m. The wall's cross-section covers the full allowed
rectangle and separates start from goal.

For A's first two routes, the independent calculation on the binary
coordinates recovered a common length of 10.071075811874525 m and clearances
of 0.5000040000000001 and 0.5000039999999997 m. The PDF's 0.001 m tie band
is for the primary metric. Secondary clearance orders these routes before
waypoint count or lexicographic order. The audit also isolated a separate
arithmetic issue where interpolating a constant coordinate could introduce
a one-ULP disturbance even for exactly equivalent clearances. A targeted
fix keeps that coordinate constant, with no secondary tolerance added.
The fix preserved ranks and serialized metrics for both successful live
outputs, so neither required regeneration. Longer floating-point
calculations can still produce tiny differences near mathematical ties.

## Session and backend audit

The first snapshot matched the original A scene. The successful B retry
installed both B obstacles and set altitude to 4 m, preserving original
scene identity, bounds, endpoints, distance limit, clearance and shortest
preference. The initial clearance error left that B snapshot intact. The
successful clearance run changed only the preference and kept both B
obstacles and the 4 m cap. C used no session. The private
session and lock remain local and ignored by Git.

The offline suite passed 76 tests after installing declared dependencies
into a fresh CPython 3.13.12 environment. The audit covered continuous
geometry, tie handling, recovery and proof boundaries, dataset path
containment, secret handling, bounded network requests and retries, atomic
file writes, and session rollback. The production planner contains no
public-case routes. Grid and visibility searches are bounded and can miss
feasible paths. Obstacle-union proofs remain outside the single-wall
certificate. Dense diversity checks can be expensive on unusually long
metric-scale routes. A compatibility test suite covers the provider
adapters. Only Gemini was contacted during Phase 5. Atomic replacement is
per file, with a local POSIX session lock.

## Submission checklist

- Completed locally: production CLI, configurable tool-calling providers,
  persisted session, result schema validation, live logs, and offline tests.
- Verified with live results: all four workflows, session retention, nine
  valid routes, independent ranking, and the Case C wall certificate.
- Pending final submission review and packaging. No ZIP, remote push or
  merge was performed.
