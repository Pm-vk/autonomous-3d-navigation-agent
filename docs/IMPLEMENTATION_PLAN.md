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
6. **Navigator AI workspace.** Serve the browser dashboard and navigation
   APIs from the local Python server. Present recorded, mock and opt-in
   live modes, validate all rendered routes through the backend, and test
   live-session continuity and responsive viewport behavior.

Phases 1–6 are implemented locally. See the [planning engine](PHASE_2.md),
[agent](PHASE_3.md), [CLI and sessions](PHASE_4.md), and
[live verification report](PHASE_5.md). The [Phase 7 audit](PHASE_7.md) is
complete. Phase 8 Docker work is next.

## Phase 7 — Compliance and release audit

- Reconcile the assignment PDF, unchanged result schema and
  [requirements checklist](REQUIREMENTS.md) against the CLI, four canonical
  live outputs, and genuine JSONL traces. Revalidate serialized routes,
  route ranking and diversity, and the Case C proof. Preserve the verified
  outputs and historical traces byte-for-byte.
- Audit the existing workspace server and CLI boundary. Check request-body
  and execution limits, origin checks, scene selection, obstacle-file path
  containment, session isolation and cleanup, duplicate submissions,
  concurrency, and provider error and secret redaction.
- Install declared dependencies in a clean environment. Run the complete
  offline suite, a CLI execution through the mock provider, and browser
  checks for the review workflows. Record the actual results and any
  remaining limitations without consuming live quota for the audit.
- Review tracked files and publication history for secrets, personal
  information and third-party materials. Confirm redistribution permission
  for the assignment PDF and supplied fixtures before any publication.
  Treat permission as a deployment and submission gate.
- Update the README, requirements checklist and audit record. Close Phase 7
  before starting the Docker implementation.

## Phase 8 — Dockerization and Render deployment preparation

The current frontend is static HTML, CSS and JavaScript served by
`scripts/serve_frontend.py` from the same Python origin as the replay
and live APIs. Recorded results and mock replays come from saved
artifacts. Live execution starts the existing `run.py` CLI in a local
workspace with per-browser, per-scene sessions. These components fit in
one container with no frontend build service or separate backend.

- Create a small Dockerfile and a restrictive `.dockerignore`. Install the
  declared Python dependencies in a cacheable layer and copy the runtime,
  frontend and approved replay assets explicitly. Exclude credentials,
  local sessions, unrelated archives and Git metadata. Run the application
  as a non-root user.
- Read `HOST` and `PORT`, preserving `127.0.0.1:8765` as the local
  default. Bind the container to `0.0.0.0` and honor Render's assigned
  port. Add `/healthz` for readiness without contacting a provider.
- Start in Recorded Live Results mode. Verify all four genuine recorded
  workflows are available without an API key. Keep offline mock available
  without credentials. If mock execution starts the CLI, bound it to the
  curated fixtures, a short timeout, and a concurrency cap. Identify replay
  and newly executed mock runs accurately in the UI.
- Disable live generation by default on the hosted service. Optional live
  generation must require an explicit server-side enable flag, an
  authentication secret and a trusted HTTPS origin, with fail-closed
  behavior when any setting is missing. Keep provider credentials
  server-side and apply request, concurrency, timeout and quota limits.
- Build and run the image locally before requesting deployment approval.
  Check non-root execution, health, port configuration, same-origin UI and
  API, all eight recorded and mock workflow views, refusal of unprotected
  live calls, and isolation of authorized sessions. Run the offline suite
  and independently recheck the four verified results.
- Document Render's Docker service settings, health path, mode controls,
  and limitations such as single-instance scheduling and ephemeral
  sessions. Deployment requires explicit approval and verified permission
  to redistribute the materials included in the image. Keep the hosted
  service unpublished until those gates are cleared. [Render Docker
  setup](https://render.com/docs/docker) ·
  [Service ports](https://render.com/docs/web-services#port-binding) ·
  [Health checks](https://render.com/docs/health-checks)

## Phase 9 — Final packaging and submission

- After an approved deployment, verify the deployed URL from a clean
  browser. Check the four recorded workflows, health, default mode, no-key
  access and disabled public live generation.
- Prepare and inspect the final submission ZIP against the assignment.
  Include the approved source, documentation, test instructions, verified
  results and genuine traces. Exclude credentials, sessions, virtual
  environments and caches.
- Keep final publishing, uploads and submission behind explicit approval.
