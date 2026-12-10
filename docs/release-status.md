# Release evidence

## Current verification

[GitHub Actions run 48622765661](https://github.com/palashmandowara/ai-code-review-agent/actions/runs/48622765661) passed all three jobs for the code revision tested on 10 December 2026.

| Area | Evidence | Scope |
| --- | --- | --- |
| Backend | 66 tests and Ruff passed | Review validation, authenticated APIs, durable queue, stale commits, and posting recovery with simulated GitHub responses |
| Browser | Four Playwright checks passed | Auth rejection, queued demo/history, mobile layout, and receipt-only recheck |
| Container | Docker Compose built and passed readiness | Path tested with PostgreSQL and Redis; not a persistent deployment |
| Live acceptance | Exact-commit verifier and private fixture prepared | The new PR event did not reach the old temporary webhook host, so the updated live run was not completed |
| Quality evaluation | 12 executable development fixtures and a six-case model pilot | Development testing and exploratory results; no general accuracy claim |

The GitHub App now starts in dashboard-only mode. The opt-in comments path validates
the base and head commits, stores findings before posting, and can reconcile an
uncertain post without sending again. See [architecture](architecture.md) and
[deployment](deployment.md#verify-a-real-app-and-model-on-a-private-draft).

## Historical live evidence

On 7 November 2026, Docker Desktop ran the local demo on Windows. The queued synthetic
finding remained in history after an API, worker and dispatcher restart. An earlier live
test used `openai/gpt-oss-20b` on a private PR and recorded both a real inline App comment
and a matching dashboard run. The temporary HTTPS tunnel for that test is closed.
This is evidence for the earlier configuration, not verification of the current posting flow.

A historical Actions run did not start its jobs; later CI, linked above, succeeded.
The project repository is public. The App test repository and its fixture PRs are private.

## What remains unverified

- Hosted uptime, deployment and a fresh end-to-end test of the current App and model.
- General review accuracy on an independent, human-adjudicated held-out set.
