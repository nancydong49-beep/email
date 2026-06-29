# ddPCR Reply Flow Fixture

This directory stores a sanitized, commit-safe end-to-end sample of the email quote reply flow.

Contents:
- `input/`: source Excel used in the sample run
- `runtime/`: sample runtime state files for the scenario
- `exports/`: generated quote workbooks
- `sent_reply.eml`: captured outbound mail example
- `summary.json`: summarized run result and references to files in this fixture

Notes:
- This directory is a reusable fixture, not a live runtime directory
- Paths inside JSON files are intentionally rewritten to fixture-local references
