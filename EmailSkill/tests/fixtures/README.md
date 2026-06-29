# Fixtures

This directory is for sanitized, commit-safe test fixtures only.

Rules:
- Put pytest fixture files here if they are stable and safe to commit
- Do not place live customer files, runtime state, or local debug outputs here
- If a file is only useful for one developer machine, keep it under `data/` and let `.gitignore` exclude it

Suggested split:
- `tests/fixtures/` for stable automated-test data
- `data/input/sample/` for sanitized manual-run examples
- `data/runtime/` for local state and operator-managed files
