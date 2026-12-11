# Production execution and persistence

Install the declared dependency with `python -m pip install -r requirements.txt`.
Use the CLI and configuration commands in the [README](../README.md).
The CLI uses the same provider adapter and deterministic agent as Phase 3.
Phase 4 verification used the offline mock and made no live API requests.

## Case A ranking audit

Replaying the deterministic `diverse` strategy that the live Gemini agent
selected reproduced the reported ordering.

| Rank | Full-precision computed length (m) | Full-precision computed clearance (m) | Waypoints |
| --- | ---: | ---: | ---: |
| 1 | 10.071075811874525 | 0.5000040000000001 | 5 |
| 2 | 10.071075811874525 | 0.5000039999999988 | 4 |

Both routes are in the same primary length tie group. The computed
clearances differ by approximately 1.3 × 10⁻¹⁵ m, so greater clearance
determines rank before waypoint count applies. The figure is a floating-point
difference, with no practical physical significance. The assignment gives a
tolerance for the primary metric only. The implementation preserves full
computed precision at ranking time and rounds when assembling the result.
A regression test captures this ordering.

## Files, state and failure handling

The composition root validates the scene and provider settings, invokes
the agent, validates the result schema and publishes the JSON. Expected errors
have assignment error codes and safe messages. A request with a bad scene or
session receives `MALFORMED_INPUT`. Provider failures use `LLM_FAILURE`.
Exhausted tool retries use `TOOL_FAILURE`. Exit code 0 means a compliant
result was written. A nonzero exit signals a failure to publish a compliant
result or invalid CLI syntax.

A version 1 session contains `session_id`, `original_scene` with canonical
path, source directory and ID, `effective_scene` with scene fields and
obstacles, and a bounded 24-entry history of request ID, status, planning
attempts and preference. History excludes request text and provider data.
Use the same original `--scene` path for all requests sharing a session.
The initial load uses the input scene. Subsequent requests use the
persisted effective scene, and obstacle replacement still reads from the
original scene directory. Corrupt, incompatible or mismatched sessions
produce an error while preserving the existing file.

A separate `.lock` file serializes cooperating CLI processes. A process waits
up to three seconds for a busy session. The lock is held through the request
and publication. The CLI first writes the result and then commits the
session after a non-error status. An error from the agent or provider leaves
the existing session untouched. If result publication fails, the session is
not committed. A failed session write results in an `OTHER` error result
when the result path is writable.

JSON files are flushed to a same-directory temporary file and renamed
atomically, with directory sync where supported. The result and session use
separate atomic renames. A crash between them can leave the new result and
the prior session, so an external caller should check the session if a
process is interrupted during publication. The advisory file lock supports
the local POSIX filesystem deployment. Scene and session files have an
8 MiB read cap. Obstacle replacement has its own bounded, directory-relative
read. Exact route diversity and finite planning remain subject to the
limits in the [planning design](PHASE_2.md).

The provider distinguishes known quota exhaustion, rate limiting,
authentication failure, unavailable models and timeouts using safe error
codes. A transient provider failure has bounded retries. The provider does
not retry known quota exhaustion, timeouts, or a retry delay longer than
five seconds. For a 429 without enough provider detail, diagnostics advise
checking both rate and quota. Raw error bodies and thought signatures are
never written to the log. The result itself includes the verbatim request,
per the assignment.

## JSONL and mock artifacts

The CLI appends to `logs/agent.jsonl`. Each record includes a UTC timestamp,
request ID, session ID or null, elapsed milliseconds, and an event type.
Provider, tool selection, retries, validation, proof and finalization events
carry trusted codes and metrics, not raw prompts or arguments. Usage is
recorded when the provider returns it. Logs flush on append and sync on
normal request completion.

The [mock results](../examples/mock_results) contain the four results and the
captured JSONL trace from actual offline CLI calls. Contract validation and
route checks run in the subprocess integration tests. Regenerate the mock
files with:

```sh
python scripts/mock_workflows.py --out-dir /tmp/navigation-mock
```

## Prepared Phase 5 live commands

Set a live tool-capable provider in `.env`. These commands use a fresh shared
session for A, B and B clearance, and a separate session for C. The second
and third requests deliberately retain the original Case A scene path.

```sh
nav_state_dir=$(mktemp -d)
python run.py --scene datasets/case_a.json --request "Find three routes and recommend the shortest." --out results/result_A.json --session "$nav_state_dir/shared.json"
python run.py --scene datasets/case_a.json --request "Use case B obstacles and limit altitude to 4 m." --out results/result_B.json --session "$nav_state_dir/shared.json"
python run.py --scene datasets/case_a.json --request "Now find the route with the greatest clearance among the feasible routes." --out results/result_B_clearance.json --session "$nav_state_dir/shared.json"
python run.py --scene datasets/case_c.json --request "Find three routes and recommend the shortest." --out results/result_C.json --session "$nav_state_dir/case-c.json"
```

The exit code alone does not indicate planning success. Check the status and
applied constraints after each request before continuing the live sequence.
