# Deployment and recovery

## Local acceptance checklist

1. Copy `.env.example` to `.env`, set a random `DASHBOARD_TOKEN`, and keep demo mode.
2. `docker compose config --quiet`
3. `docker compose up --build -d --wait`
4. Visit `/ready`, sign in, and submit the example diff.
5. Verify the review moves from queued to completed and has one demo finding.
6. `docker compose restart api worker dispatcher` and verify the history remains.
7. Inspect `docker compose logs --tail=100 api worker dispatcher` for failures.

## Private server deployment

Use a server you control with Docker Compose. Keep the API bound to loopback as supplied;
terminate HTTPS at a reverse proxy forwarding to `127.0.0.1:8000`. Expose only the HTTPS
port and necessary administration access. Never expose Redis/PostgreSQL ports. Supply
secrets through your host's secret mechanism. Configure the GitHub App webhook to the HTTPS
URL. Confirm readiness, a manual model review, then a fresh GitHub test PR in dashboard-only
mode. Verify the App can read the PR and populate the dashboard without posting. If you
intend to enable posting, grant pull-request write permissions, set
`GITHUB_PUBLICATION_MODE=comment`, and repeat on a test PR before expanding access.

This repository does not create a paid host, domain, managed database, or TLS certificate.
Choose those separately. Shared-token access is appropriate for a private single-owner
portfolio demo, not a multi-tenant public service. Do not post the access token publicly.

## Database backup

```sh
docker compose exec -T db pg_dump -U review review > review-backup.sql
```

Store backups privately because they contain source code. Restore into a separate database
first and verify before replacing any active database. Do not use `docker compose down -v`
on a deployment you want to keep; that removes persistent volumes.

## Troubleshooting

- **Queued for a long time:** check dispatcher/worker and Redis readiness. The SQL outbox
  retains undelivered work during queue outages.
- **Failed:** check worker logs and model/GitHub configuration. Fix the cause, then retry
  from the dashboard. Retries can cause additional model usage.
- **Posting unconfirmed:** the draft findings are safe in the dashboard. **Recheck GitHub**
  looks up the first attempt only. If the review is not visible, inspect the PR manually;
  the worker will not issue another post for that run.
- **Skipped:** split a diff exceeding 30,000 characters into smaller PRs.
- **Stale:** the PR changed or closed before publication; open/update it to trigger a new run.
- **No dashboard record from Actions:** the standalone Actions reviewer has no connection
  to the App database. Use the GitHub App path for a unified dashboard demo.
- **GitHub CI startup_failure with no jobs:** inspect the run page's workflow annotations
  and account/repository Actions settings. Do not interpret this as a failing pytest run.
  For historical run `42368390146`, the owner reported an account billing issue. A
  [later CI run](https://github.com/palashmandowara/ai-code-review-agent/actions/runs/48622765661) passed all three jobs.

## Upgrade

Back up the database. Build the new image, then recreate API, dispatcher, and worker together.
Posting state uses existing review metadata; no schema change is required. Upgrades default
to dashboard-only unless you explicitly opt in to comments.

## Verify a real App and model on a private draft

Use a private test repository already installed on the test App. Open a draft containing
only the new file `acceptance/invoice_total.py`, with a function named
`invoice_total_cents(unit_price_cents, quantity)` whose sixth line incorrectly returns
`unit_price_cents + quantity`. This is synthetic data; never merge the fixture.
Keep any provider key, GitHub App key, and webhook secret in the host environment.

With a reachable GitHub webhook and a worker using `REVIEW_MODE=model`, open the fresh
draft or redeliver its opened event. Run this from the configured API container, replacing
the repository, PR number, and installation ID:

```sh
docker compose exec -T api python -m review_agent.live_acceptance OWNER/PRIVATE-TEST-REPO 3 --installation-id INSTALLATION_ID
```

The check requires the exact draft head, a stored real-model result on the expected
line, and no GitHub comment in dashboard-only mode. It does not infer webhook transport
from dashboard state alone: corroborate the delivery in the App's recent-deliveries page.

If the tunnel is unavailable, add `--submit-local`. This submits the signed fixture event
to localhost after verifying the real private PR. The real model and GitHub reads are
still required; this path does **not** prove GitHub reached the public webhook.

To test inline posting, use a fresh fixture head, set `GITHUB_PUBLICATION_MODE=comment`
and grant the test App pull-request write permission. Add `--expect-comment` to also verify
the actual review ID, head commit, and inline comment at the fixture line. Do not run
both stages on the same head; review jobs are deduplicated. A pass is end-to-end acceptance
for one synthetic case, not a model accuracy benchmark.
