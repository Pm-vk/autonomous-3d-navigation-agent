# Assignment requirements and verification

Read with the assignment PDF, the supplied result schema, and the public datasets.
The PDF governs behavior and the schema governs the output structure. The sample
illustrates that structure. Its claimed metrics and validity must be recomputed
before accepting any of its routes.

| Source | Requirement | Verification | Phase |
| --- | --- | --- | --- |
| PDF §§2–4 | Parse general JSON scenes with finite XYZ coordinates, inclusive bounds, AABBs, altitude cap, travel limit, clearance and default shortest preference | Parse all public scenes and generated scenes. Reject malformed inputs and inverted boxes. | 1 |
| PDF §§3–4, schema | Route is 2–30 points, starts and ends at the requested coordinates, and obeys bounds, altitude, total length and continuous Euclidean clearance within 1e-6 m | Test endpoint mismatch, malformed waypoints, direct intersection with clear endpoints, diagonal corner distance, duplicate points, tangency, and tolerance boundaries. | 1 |
| PDF §§3–4 | Compute sum of segment lengths and minimum route-to-box distance | Verify analytic segment cases and multi-segment totals. Check serialized metrics to three decimals. | 1, 4 |
| PDF §§3–4 | Return at most three pairwise-distinct valid routes using symmetric sampled distance at 0.02 m and threshold 1.5 m | Test directional asymmetry, threshold boundary, endpoint inclusion and pairwise selection from a bounded candidate pool. | 2 |
| PDF §§3–4 | Rank by requested primary metric, apply 0.001 m primary tie tolerance, then secondary metric, waypoint count and lexicographic order | Test both preferences, tie boundaries, chained near-ties and candidate input permutations. | 2 |
| PDF §§1, 3, 7–8 | LLM interprets requests and genuinely chooses tools. Deterministic code generates, measures and validates routes. Maintain attempt and validation state. | Inspect tool-call traces with stub and live provider. Stub chooses different strategies after different validation outcomes. | 3, 5 |
| PDF §§3–5, 7 | Validate every generation result, reject invalid routes and retry within 12 generation calls and at most three retries per failed tool call | Test invalid-to-valid recovery, repeated calls, transient tool failures, capped retries and attempt exhaustion. | 3 |
| PDF §5, schema | Write one schema-valid result per request. Include verbatim request, applied constraints, metrics, rank, recommended ID, attempts, explanation and conditional payloads. | Validate each emitted status against the preserved schema and test semantic invariants such as contiguous ranks, valid routes and matching recommendation. | 4–5 |
| PDF §5, schema | Three routes means ok. One or two means partial with justified shortfall. Zero routes means proven infeasible, not_found after 12 attempts without proof, or error for malformed input or unrecovered failures. | Test all statuses, full-wall proof, invalid endpoints, distance bound, narrow corner gaps and search failure without proof. | 2–5 |
| PDF §§6–7 | Support required CLI plus optional session. Retain all unchanged constraints and resolve case references in the original scene directory. Exit 0 when result is written. | Run CLI against temporary output/session files. Check sequential obstacle/altitude and preference changes, reused route revalidation, malformed input and exit codes. | 4–5 |
| PDF §8 | Support OpenAI-compatible and Ollama through one provider setting. Keep keys out of Git. Run offline tests with stub. | Assert Gemini alias and reasoning effort, secure dotenv precedence, provider errors and mock CLI execution without network. | 3–5 |
| PDF §§7–8 | Log tool calls, retries, validation and decisions. Include sample logs from actual runs. | Parse JSONL and reconcile attempt and retry totals with the result. | 4–5 |
| PDF §9 | Deliver four actual outputs for A, B, B clearance, and C. Use the same session for A and both B requests. | Run required CLI sequence with a live LLM. Verify output schema, routes, session retention and Case C reasoning. | 5 |
| PDF §8 and master prompt | README with setup, usage, test command, workflow, algorithms, assumptions and limitations. Include dependency and env templates, ignore rules and AGENTS.md. | Run documented commands and inspect repository for credentials and unsupported claims. | 6 |

## Interpretation decisions

- The symmetric diversity metric is the maximum of the two directed maximum
  nearest-neighbor distances, as implied by the existence of a far-away point
  in either direction. Sample by cumulative arc length and include both endpoints.
- Ranking uses deterministic groups anchored at the best remaining primary
  value. Pairwise approximate equality can otherwise produce non-transitive
  comparisons.
- Clearance zero follows the PDF's written distance inequality, which permits
  zero measured separation even where a segment intersects an obstacle. A
  positive requirement at or below 1e-6 m likewise permits zero measured
  clearance under the tolerance. Both cases are covered by offline tests.
- Endpoint identity is exact. The 1e-6 m tolerance applies to physical
  inequalities. Bounds and altitude can be checked at waypoints by convexity.
- For an empty obstacle set, clearance is unbounded internally. Result
  assembly uses the largest finite Python float as its JSON reporting sentinel
  and describes the clearance as unbounded.
- Case C has no quoted request. Use the Case A discovery request in a fresh
  session. The B clearance request changes ranking preference while retaining
  the assignment's up-to-three output contract.
- A wall proof must certify coverage of an entire allowed cross-section under
  the Euclidean distance rule and tolerance. Expanded axis-aligned corners
  alone do not certify such coverage.
- Reserve budget-exhaustion results for all 12 attempts. A separate agent
  turn cap reached earlier with no justified final result is an LLM failure.

## Phase 4 verification

- The CLI integration suite launches separate processes for all four mock
  workflows and validates every result against the supplied schema.
- Result tests cover `ok`, `partial`, `not_found`, `infeasible` and `error`,
  including corrupted sessions, rollback, bounded tool retries and exit codes.
- The Case A ranking regression uses full-precision secondary clearance.
- Prepared live commands and labeled offline artifacts are linked in
  [Phase 4](PHASE_4.md). The separate live submission runs remain Phase 5 work.

## Phase 5 verification

- The production CLI completed A and the B obstacle/altitude update with
  Gemini 3.8 Flash. Gemini 3.5 Flash-Lite completed the B clearance request
  and independent C. All four canonical result files pass the schema.
- The standalone verifier independently confirmed nine serialized routes,
  ranking, separation, and the Case C wall proof. Session and trace checks
  confirmed that B clearance retained the Case B obstacles and 4 m cap.
- The provider limiter spaces calls, counts retries, records throttling and
  honors server retry deadlines. The offline suite passed 76 tests.
- Earlier schema-valid provider errors remain in `results/live/attempts/`.
  See [Phase 5](PHASE_5.md) for measurements and reproduction commands.
  Final packaging remains pending.

## Phase 7 audit

The [28-check compliance matrix](PHASE_7.md#compliance-matrix) ties each PDF
and schema requirement to implementation, tests and live evidence.
All four recorded workflows revalidated, and a documented clean install
passed 86 offline tests. The developer's ignored provider configuration
stays outside clean exports. Redistribution permission, Docker and Render
verification, and final packaging remain separate release gates.
