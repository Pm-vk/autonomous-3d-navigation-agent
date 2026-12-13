# Phase 7 · Compliance and release audit

Audit date: 13 December 2026 (India Standard Time). The source is the
three-page [VAVETEK assignment](../VAVETEK_Applicant_Assignment.pdf) and the
unchanged [Draft 2020-12 result schema](../schema/result.schema.json).
This was an offline audit. The four genuine live recordings are Phase 5
evidence, with no new Gemini requests.

## Compliance matrix

The score counts independent acceptance checks below equally. **Clean
release inputs pass 28/28 (100%)**. The developer checkout passes **27/28
(96.4%)** under a literal reading of the no-key-in-project-folder clause.
Its protected, ignored local `.env` contains the user's live credential.
The credential was absent from the clean source export, historical Git
blobs scanned for secrets and submission evidence. These scores describe
assignment coverage. Publication permission and deployment are separate gates.

Evidence labels **A**, **B**, **BC**, and **C** refer to the preserved
[canonical results](../results) and the [original live trace](../logs/live_phase5.jsonl)
and [Flash-Lite trace](../logs/live_phase5_flash_lite.jsonl). The
[offline mock trace](../examples/mock_results/mock_trace.jsonl) is labeled
separately. Test filenames refer to the [offline suite](../tests/).

| # | Requirement and source | Implementation | Verification and evidence | Release |
| --- | --- | --- | --- | --- |
| 01 | PDF §§1–2. General JSON point-drone scenes with metre units, bounded XYZ and AABBs | [Scene parser](../nav_agent/scene_input.py), [planning strategies](../nav_agent/planning/strategies.py) | `test_phase1` supplied inputs and unseen scenes, `test_phase2` unseen narrow passage and obstacle-free scene | Pass |
| 02 | PDF §3. Interpret preferences and natural-language constraint changes | [Agent runner](../nav_agent/agent/runner.py), [system prompt](../nav_agent/agent/system_prompt.md), [constraint tools](../nav_agent/agent/tools.py) | B changes obstacle set and altitude, BC changes preference. `test_agent` covers endpoint, distance and clearance edits | Pass |
| 03 | PDF §§3, 8. Model selects real tools and deterministic code performs planning and validation | [Provider](../nav_agent/agent/provider.py), [runner](../nav_agent/agent/runner.py), [tools](../nav_agent/agent/tools.py) | Native provider responses and named tool exchanges in A, B, BC, C. `test_provider` verifies normalized tool calls | Pass |
| 04 | PDF §4, schema `waypoints`. Exact endpoints, straight segments, finite coordinates and 2–30 points | [Validator](../nav_agent/validation.py) | Independent checks on all nine output routes and `test_phase1` shape and endpoint cases | Pass |
| 05 | PDF §4. Inclusive bounds and maximum altitude across each segment | [Validator](../nav_agent/validation.py) | Independent boundary checks. B and BC retain the 4 m cap. `test_phase1` covers bound and altitude violations | Pass |
| 06 | PDF §4. Continuous Euclidean box clearance with 1e-6 m tolerance | [Geometry](../nav_agent/geometry.py), [validator](../nav_agent/validation.py) | Rational recomputation for all nine routes. `test_phase1` covers crossings, tangency, corner minima and random cases | Pass |
| 07 | PDF §4. Maximum total travel distance | [Validator](../nav_agent/validation.py), [infeasibility proofs](../nav_agent/infeasibility.py) | Independent length and distance checks. `test_phase1` covers distance limit and tolerance | Pass |
| 08 | PDF §4, schema `route`. Compute length and minimum clearance and report to three decimals | [Result assembly](../nav_agent/agent/result.py) | All nine live metrics recomputed from serialized waypoints. A, B, BC numeric values agree | Pass |
| 09 | PDF §§3–4. Up to three distinct valid routes, 0.02 m samples and symmetric 1.5 m separation | [Route selection](../nav_agent/route_selection.py) | All live pairs checked by a separate exhaustive sample comparison. `test_phase2` covers thresholds, direction and non-greedy triples | Pass |
| 10 | PDF §4. Primary 0.001 m ties, secondary metric, waypoint count, lexicographic order and rank-one recommendation | [Ranking](../nav_agent/route_selection.py) | Independent ranking of A, B, BC. `test_phase2` covers the comparator and the removed-anchor regression | Pass |
| 11 | PDF §§3, 7. Reject invalid candidates and use feedback to retry a different strategy | [Tools](../nav_agent/agent/tools.py), [runner](../nav_agent/agent/runner.py) | Offline A mock trace records direct candidate rejection and a subsequent diverse generator call. `test_agent` checks this feedback | Pass |
| 12 | PDF §4, schema `attempts`. At most 12 generator invocations with candidate validation and accurate counting | [Tools](../nav_agent/agent/tools.py), [runner](../nav_agent/agent/runner.py) | Recorded attempt counts 2, 2, 2, 3 match budget events. `test_agent` and `test_cli` cover limits and retry counting | Pass |
| 13 | PDF §§4, 7. No more than three retries per failed tool call | [Runner](../nav_agent/agent/runner.py) | `test_cli` simulated tool retry exhaustion and `test_agent` permanent failure and attempt 12 | Pass |
| 14 | PDF §5 and supplied schema. One schema-valid JSON result, all required fields, exact request, only validated routes and computed explanation | [Output writer](../nav_agent/runtime/results.py), [assembly](../nav_agent/agent/result.py) | Independent validator checks all four live files. `test_cli` checks schema and exact request text | Pass |
| 15 | PDF §§5, 7. Status cardinality and proof vs exhausted search | [Assembly](../nav_agent/agent/result.py), [proofs](../nav_agent/infeasibility.py) | C proves infeasibility. `test_cli` exercises all five supported statuses across its cases. `test_phase2` verifies conservative proof boundaries | Pass |
| 16 | PDF §6. Exact `run.py --scene … --request … --out …` interface and exit 0 when written | [CLI](../run.py), [runtime](../nav_agent/runtime/cli.py) | Clean installation ran production CLI through all four mock executions. `test_cli` verifies output failure and result-producing errors | Pass |
| 17 | PDF §6. Stateful `--session` and obstacle resolution relative to original scene | [Session repository](../nav_agent/runtime/session.py), [obstacle loader](../nav_agent/agent/state.py) | A, B, BC share one recorded session ID. C is independent. `test_cli` checks cross-process retention and rollback | Pass |
| 18 | PDF §7. Preserve unspecified constraints, maintain validation state and replan on changes | [Agent state](../nav_agent/agent/state.py), [tools](../nav_agent/agent/tools.py) | B changes only obstacles and altitude. BC changes only ranking preference. `test_agent` covers stale candidate invalidation and revalidation | Pass |
| 19 | PDF §8. Select OpenAI-compatible or local Ollama through one provider setting | [Config](../nav_agent/runtime/config.py), [provider](../nav_agent/agent/provider.py) | Genuine Gemini via OpenAI-compatible transport. `test_provider` and `test_runtime_config` cover Ollama wiring with injected transport | Pass |
| 20 | PDF §8. One offline command tests success, invalid route, infeasibility, malformed input and simulated tool failure | [README](../README.md), [CLI suite](../tests/test_cli.py) | All 86 tests passed in a fresh environment. Offline mocked CLI verified all four workflows | Pass |
| 21 | PDF §8. Setup, run and test commands, architecture, assumptions and limitations | [README](../README.md), this report | Commands executed from a clean source export. Actual desktop and mobile screenshots linked | Pass |
| 22 | PDF §8. Dependency declarations and credential-free template | [Requirements](../requirements.txt), [environment template](../.env.example) | README's standard pip installation succeeded with only the declared requirements | Pass |
| 23 | PDF §8. No API keys in material delivered | [Ignore rules](../.gitignore), [config loader](../nav_agent/runtime/config.py) | Snapshot and history scan checked for the exact configured key and known credential shapes. Local mode-600 `.env` stays outside the clean export | Pass in release |
| 24 | PDF §§7–8. JSONL tool calls, validation outcomes, retries and decisions | [Runtime log](../nav_agent/runtime/logging.py), [agent events](../nav_agent/agent/events.py) | Both genuine traces reconcile to seven requests, four completions and three failed attempts. Earlier B provider retries and successful candidate validation are preserved | Pass |
| 25 | PDF §9. A shortest request and canonical file | [A result](../results/result_A.json) | A uses exact quoted request, Gemini 3.8 Flash and two attempts. Three distinct routes passed | Pass |
| 26 | PDF §9. B obstacle and altitude update in the A session | [B result](../results/result_B.json) | Exact quoted update, same session, O1/O2 and 4 m cap, shortest preference and other constraints retained. Three routes passed | Pass |
| 27 | PDF §9. Clearance follow-up in the same session | [B clearance result](../results/result_B_clearance.json) | Exact quoted follow-up, same session, O1/O2 and 4 m cap retained. 3.000 m recommended clearance independently recomputed | Pass |
| 28 | PDF §9. Independent C with proof or compliant unresolved result | [C result](../results/result_C.json) | No inherited session. Three attempts and the separating wall certificate at X = 5 m independently verified | Pass |

No proof of globally best or exhaustive route discovery is claimed. The
recommendation is the top-ranked member of the returned diverse set, using
full-precision computed metrics.

## Mathematical and session review

- An axis-aligned box and the allowed altitude half-space are convex, so
  endpoint comparisons cover every point of a straight segment for those
  constraints. Clearance is the minimum of a piecewise-quadratic function
  using face-crossing breakpoints and interior minima. The independent
  verifier uses rational arithmetic over serialized binary coordinates.
- Diversity samples at 0.02 m of cumulative path length and includes both
  endpoints. Both directed maximum nearest-neighbor distances are checked.
  Verified minimum pairwise separations were 1.767781 m (A), 1.764629 m (B),
  and 2.197557 m (BC).
- Tie groups anchor on the best remaining primary value so chained
  approximate ties have deterministic results. The candidate pool now
  re-anchors on the final subset after diversity selection. A regression
  reproduces the bug that occurred when the first anchor was excluded.
  Secondary metrics precede waypoint count and lexical order. Floating-point
  calculations can still distinguish mathematically equivalent values at
  extremely small scales. The verified A rank order survives an independent
  clearance calculation.
- Infeasibility uses an invalid endpoint, the Euclidean distance lower bound,
  or a separating single-obstacle cross-section. The wall certificate checks
  every cross-section corner against the rounded Euclidean clearance
  neighborhood. Convexity bounds the remaining section. Case C's X = 5 m
  certificate is independent of planner search failure.
- The CLI serializes session writers with a per-file POSIX lock and replaces
  JSON files atomically. It keeps state across requests and rolls back
  updates on agent errors. A and B clearance use the same session as B in the
  trace. Web jobs use per-tab capability tokens and per-base-dataset sessions.
  The server serializes mission workers and the tested browser token cannot
  read another tab's job.

## Security and dashboard findings

| Finding | Phase 7 result |
| --- | --- |
| Default request logging included opaque URLs carrying tab and job access tokens | Access logs now emit response status and byte count without the request path. Redaction is tested. Earlier local console output is outside the tracked release. |
| HTTP could start unbounded handler threads or wait indefinitely on a stalled body | Capped concurrent handlers at 16, with socket timeouts and a five-second total body deadline. Oversize, contradictory framing, deeply nested or truncated bodies are rejected. HTTP mission bodies are capped at 8 KiB and commands at 4,000 characters. |
| Read endpoints had no local Host check and submission depended only on a fixed Origin | Local Host and exact matching Origin are checked. Browser assets are same-origin with frame protection, no referrer, no MIME sniffing and a restricted CSP. Curl and HTTP regression cases verify the boundary. |
| Long-lived dashboard runs could accumulate results, scroll back in the timeline or display old routes after a failed replay | A scene stores the latest result and one rotated trace archive. Polling preserves timeline position. Replay switches clear the previous view. Live mode uses Case B as its base scene while clearance ranking comes from the command. |
| Paths and credentials | Static and replay routes select fixed allowlisted files. Browser identifiers are shaped tokens. Obstacle case names resolve relative to the original scene using a directory file descriptor, regular-file checks and symlink refusal. CLI avoids unsafe result targets. Keys enter the provider transport from local configuration, with redirect refusal and redacted error logging. |

The source scan covered the configured credential and known key patterns in
tracked history. The history contains a personal Git identity, and assignment
redistribution remains unconfirmed. Review both before any public release.
The provider key is not a web credential. Current web access is loopback-only
and relies on the local machine's trust boundary. A local process with access
to the port and an intact bearer token can read that workspace session.

## Clean installation, browser audit and artifact integrity

A clean Git source export with no configured key used the README commands
`python -m venv .venv`, activation and
`python -m pip install -r requirements.txt` on CPython 3.13.12.
The credential-free template was copied with mode 600. The four offline
production CLI runs returned `ok`, `ok`, `ok`, and `infeasible`. All **86
offline tests passed**, including the previous 79 and seven new audit
regressions. Headless Chrome checked four exact viewport sizes and all eight
recorded/mock views. It exercised route selection, camera changes,
infeasibility, no-key startup and a replay-error response. Current captures
are in [frontend/screenshots](../frontend/screenshots).

The clean checkout independently validated all four result files and
reconciled the 271 genuine JSONL events across seven requests. Git comparisons
against the Phase 5 checkpoint confirmed the result files, original datasets,
example, schema and both historical trace files are byte-for-byte unchanged.

## Limitations and Phase 8 readiness

The audit clears the project for local Docker work. Render and Docker
validation are still pending. The existing local Host/Origin checks must be
adapted to an explicitly trusted hosted origin, with public live generation
disabled by default. Container health, non-root execution and deployment
security belong to Phase 8. No image was built or deployed in this phase.

Planner searches and proof types are bounded. Very long routes can make
exact 0.02 m diversity sampling expensive, and numerical precision is
limited by finite-precision coordinates. The schema cannot encode infinite
clearance, so obstacle-free scenes use the documented finite sentinel.
CLI session and result replacement are individually atomic, with a
crash window between the two files. Browser workspaces and rate pacing
are local to one server instance. Ollama transport compatibility was
tested offline. The four genuine live workflows used Gemini, with no
additional provider calls during this audit.
