# Implementation plan

1. **Domain and validation.** Add immutable scene and obstacle types, a strict
   scene JSON parser, exact segment-to-AABB distance, and route validation
   with full-precision metrics. Preserve the supplied assets byte for byte.
2. **Planning.** Define a pluggable planner returning candidates, implement
   direct, visibility graph and sparse A* strategies, and vary corridors and
   clearance objectives. Bound search and candidate storage. Validate smoothed
   routes and select the best pairwise-distinct subset. Add conservative
   mathematical proofs for endpoint, distance and separator failures.
3. **Agent.** Define typed tool inputs and an LLM adapter interface. Implement
   OpenAI-compatible, Ollama and scripted test providers. The controller owns
   attempts, retries and turn budget, and validates every generated candidate.
4. **Integration.** Add the required CLI, atomic versioned session repository,
   original-scene obstacle lookup, JSONL logging, and schema-checked result
   serialization. Keep geometry and provider calls outside persistence.
5. **Verification.** Run offline tests for normal and failure paths. Execute
   the three session-linked requests and an independent C run using a live
   provider when available. Validate emitted artifacts and record actual
   measurements.
6. **Submission.** Document setup, workflow, algorithm rationale, scale limits,
   environment variables and reproducible commands. Review submission files
   against the requirements mapping before considering optional visualization.

Phases 1–4 are implemented and verified offline. See the [deterministic planning
engine](PHASE_2.md), [autonomous agent](PHASE_3.md) and [production CLI with
persistent sessions](PHASE_4.md). Phase 5 runs the live submission sequence
and checks the resulting artifacts.

[Phase 5 evidence](PHASE_5.md) is available for the two completed live
workflows. The B clearance and C workflows remain blocked on provider quota
and rate limits.
