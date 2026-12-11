# Repository guidance

Use the assignment PDF for behavior and schema/result.schema.json for the
result contract. Preserve the original datasets, schema, and sample. Derive
routes and metrics from scene data and validate every generated candidate.

Keep LLM tool selection separate from deterministic geometry and validation.
Use metres throughout and retain full precision until output serialization.

Run the offline suite with `python3 -m unittest discover -s tests -v`.

## Git workflow

- Keep `main` as the integration branch and use `feature/<scope>` for
  feature work.
- Inspect status and diffs before staging. Stage explicit paths and leave
  unrelated changes in the working tree.
- Make atomic Conventional Commits in dependency order. Run the offline
  suite before integration and record actual test results in the handoff.
- Keep credentials, local environment files, virtual environments and
  generated caches out of Git. Review the staged diff for sensitive data.
- Before publishing, review tracked files and reachable history for secrets,
  personal information, and third-party materials that may require
  permission. Verify the destination and check remote branches. Integrate
  divergent history through normal Git operations and never force-push or
  rewrite history without explicit approval.
