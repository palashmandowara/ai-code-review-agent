# Security and operations

- Verify `X-Hub-Signature-256` before processing a webhook and keep its secret out of version control.
- Store GitHub App private keys and model credentials as environment secrets; never include them in benchmark output.
- Treat repository text and model output as untrusted. Source is supplied as data to the model. Validate schemas and changed line locations before posting.
- GitHub source is fetched at the PR head SHA. The worker checks both PR commits before publication. Comments are opt-in. Before the
  one post attempt it commits a private receipt marker and stores the findings. An ambiguous
  result is held for reconciliation; a retry reads GitHub without reposting.
- Ruff parses changed Python content through stdin in isolated mode without project configuration. The worker does not run repository code or fetch executable artifacts into its container.
- The context fetch has file count, file size, and prompt size limits. Diffs exceeding 30,000 characters are explicitly skipped or rejected; this avoids silently reviewing only part of a change.
- Docker Compose is a local setup. A public deployment needs HTTPS, network restrictions for PostgreSQL and Redis, managed secrets, backups, logs, and alerts. Rotate keys after accidental disclosure.

Residual risks: this is not an exactly-once delivery guarantee. A crash before a POST can
leave a run unconfirmed even if nothing was sent. A delayed or deleted receipt or a review
outside the bounded lookup can also leave an unconfirmed run. Rechecks deliberately never
repost. The optional independent Actions workflow has no database ledger and does not
offer this recovery guarantee. Model prompt injection may still influence output despite
instructions; provider policies govern private-code transfer. This change uses existing
database fields and requires no new schema migration.



Dashboard APIs require DASHBOARD_TOKEN and do not persist it in browser storage. Manual
reviews are queued and never publish to GitHub. Their source/context/results are retained
in PostgreSQL, so backups are sensitive. A shared token is not multi-user authorization.
The supplied Compose API is loopback-only; use HTTPS and network restrictions on a host.
The container runs as a non-root user. Redis uses a persistent AOF volume. Job delivery uses a SQL outbox and per-run locks. An App run in an uncertain posting state
will not automatically post again.
