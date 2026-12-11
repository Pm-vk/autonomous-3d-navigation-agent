# Live verification and backend audit

Phase 5 is blocked on Gemini quota. A and the B obstacle/altitude request
completed with `gemini-3.8-flash`. The B clearance request failed before tool
selection with `PROVIDER_QUOTA_EXHAUSTED`, and the independent C request
failed before tool selection with `PROVIDER_RATE_LIMITED`. All four CLI outputs passed the
supplied schema. The two error outputs are now archived under
[`results/live/attempts/`](../results/live/attempts), leaving their submission
paths open for completed live runs. No mock output was substituted. The authenticated project must have usable quota to
finish the two remaining workflows.

## Quota follow-up

A read-only model catalog request authenticated with the configured Gemini
key still listed `gemini-3.8-flash` and the tool-capable
`gemini-3.1-flash-lite`. Catalog listing confirms model discovery. The
project's remaining generation quota could not be verified because the
authenticated AI Studio dashboard was inaccessible from this environment.
No generation requests were sent during this follow-up, and the saved A
and B results and live trace remained byte-for-byte unchanged. The existing
session still matches the full expected B scene.

If the project shows available free-tier quota for the alternative, it uses
`LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-3.1-flash-lite`,
`LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`,
`LLM_REASONING_EFFORT=low` and `LLM_TIMEOUT=120`. No provider, model
configuration, or billing setting was changed.
[Google project rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) ·
[Flash-Lite capabilities](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite)

## Production commands

The PDF's exact filenames take precedence over the proposed names under
`results/live/`. The PDF gives no quoted request for C, so C used the
standard Case A discovery request with no session argument. The shared
session started fresh. These commands show the configuration and arguments
used. B was retried after the initial HTTP 503 responses. C was first
attempted after the initial B failure. After the B retry succeeded, the
clearance request was run after a 65-second pause. The subsequent C retry
was held when clearance returned quota exhaustion.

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

The CLI reads the key from the ignored mode-600 `.env`. To resume this run,
keep the B session and run only the final two commands when the project has
quota. Check the JSON status after each invocation. A CLI exit code of 0
confirms that a schema-compliant file was written.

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
| B clearance | error, HTTP 503 then quota exhaustion | 2.075 | 1.968 | 0 | 2 | — | 0 | 0 | 1 | 0 | — |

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
status semantics, budgets, ranking, and recommendation. The command below
currently reports both blocked workflows and exits nonzero.

```sh
python scripts/verify_live.py --trace logs/live_phase5.jsonl
```

| Result | Ranked lengths (m) | Ranked clearances (m) | Minimum pairwise sampled separation (m) |
| --- | --- | --- | ---: |
| A | 10.071, 10.071, 11.536 | 0.500, 0.500, 0.500 | 1.767781 |
| B | 10.071, 11.536, 11.536 | 0.500, 0.500, 0.500 | 1.764629 |

All six serialized routes passed endpoints, bounds, altitude, continuous
clearance, distance, rounded metric, diversity and rank checks. Case C has
no live proof because the model request failed. The offline certificate
was independently checked at X = 5 m. Its wall covers the allowed
cross-section within the clearance tolerance.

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
preference. The clearance error left that B snapshot intact. C was invoked
without a session and did not inherit the shared constraints. The private
session and lock remain local and ignored by Git.

The offline suite passed 73 tests after installing declared dependencies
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
- Verified with live results: A and B including session retention, six valid
  routes and independent ranking.
- Pending live completion: B clearance preference update and independent C
  proof or assignment-compliant unresolved status.
- Pending final submission review and packaging. No ZIP, remote push or
  merge was performed.
