# Architecture

```mermaid
flowchart TD
  G[GitHub webhook] --> A[FastAPI]
  U[React dashboard] --> A
  A --> D[(PostgreSQL runs and outbox)]
  D --> Q[Dispatcher]
  Q --> R[Redis and RQ]
  R --> W[Review worker]
  W --> L[LLM and static analysis]
  W --> D
  W -. Optional posting .-> C[GitHub inline comments]
```

## Reliability boundaries

The API commits a review and an outbox record in one database transaction before returning
202. The dispatcher retries delivery while Redis is unavailable. Stable job IDs recover a
crash after enqueue but before SQL acknowledgement. RQ retries failures twice, with 60/180
second intervals. Per-run Redis locks serialize duplicate deliveries; completed runs are
not reprocessed. A 300-second job timeout bounds each attempt.

Queue delivery is at least once. GitHub App reviews default to dashboard-only. For
optional posting, the worker checks the current base and head, then stores the findings
and an opaque marker before attempting the POST. On a timeout or crash, a retry only
looks up that marker. It does not rerun the model or post again.

The GitHub POST and SQL commit are not atomic. A run can remain unconfirmed if the attempt
never reached GitHub or the receipt is not visible. The standalone Actions reviewer does
not use this ledger. The per-run Redis lease is 330 seconds; keep it longer than the
300-second job timeout.

The dispatcher reconciles terminal lost/failed RQ jobs to visible failed runs. Retry is an
explicit dashboard operation for failed runs. Persistent Redis AOF and PostgreSQL volumes
protect normal restarts; the SQL outbox preserves jobs not yet dispatched.

## Review approaches

All approaches share the output schema and added-line validator. `plain` sees the diff.
`context` also sees bounded changed/related files. `tool` adds Ruff diagnostics. Context mode
no longer runs Ruff unnecessarily. No submitted code is imported or executed by the app.
Oversized diffs are explicitly skipped or rejected, rather than silently truncated.

## Storage

`review_runs` and `findings` store GitHub results. New GitHub run metadata includes the
bounded diff. `manual_review_runs` stores manual diff/context/results. `review_outbox` tracks
queue delivery. Dashboard list responses omit source/finding text; detail requires the
same authenticated token. There is no automatic retention deletion yet.

## Evaluation

Location matching is a diagnostic metric. Human adjudication separately matches a finding's
meaning to a labeled defect, with rationale and hashes. Multiple findings for one bug cannot
inflate true positives. Verified development fixtures prove the labeled behavior locally;
they do not independently measure a model's generalization.
