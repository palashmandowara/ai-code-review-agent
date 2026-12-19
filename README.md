# AI Code Review Agent

Review a GitHub pull request or a pasted diff. The agent reports findings with a file, added line, and supporting evidence. The dashboard keeps review history and failures visible. Inline GitHub comments are opt-in.

[![CI](https://github.com/palashmandowara/ai-code-review-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/palashmandowara/ai-code-review-agent/actions/workflows/ci.yml)

**[Watch the 17-second dashboard demo](docs/media/ai-code-review-demo.mp4)** · [Read the architecture](docs/architecture.md) · [See what’s verified](docs/release-status.md)

## Try it locally

Use Docker with Compose. On Windows, follow the [PowerShell walkthrough](docs/local-demo-windows.md). From a clone:

```sh
cp .env.example .env
# Set DASHBOARD_TOKEN in .env to a long random value.
docker compose up --build -d --wait
```

Open <http://localhost:8000>, enter your token, then choose **New review → Load example → Run review**. The sample review enters the queue and appears in history when it finishes. Demo mode uses a deterministic rule, so it needs no GitHub App or model key.

## Choose a review mode

| Mode | Setup | What it does |
| --- | --- | --- |
| **Local demo** | Use the supplied `.env.example`. | Exercises the queue, validation, and dashboard with a labeled synthetic example. |
| **Manual model review** | Set `REVIEW_MODE=model` and configure an OpenAI-compatible endpoint, model, and key. | Reviews a pasted diff and optional supplied context. Results stay in the dashboard. |
| **GitHub App** | Install a read-only App on a trusted test repo and configure the HTTPS webhook. Follow the [deployment guide](docs/deployment.md#private-server-deployment). | Reviews changed lines from PR events. Dashboard-only is the default. Set `GITHUB_PUBLICATION_MODE=comment` and grant PR write access only when you want comments. |

GitHub-triggered reviews can use the diff alone, add bounded repository context, or add Ruff diagnostics. Those are three input configurations, not three separately trained models. The agent does not execute submitted code, apply fixes, or merge PRs.

## How it works

```mermaid
flowchart LR
    GH[Signed GitHub webhook] --> API[FastAPI]
    UI[Manual diff] --> API
    API --> DB[(PostgreSQL and SQL outbox)]
    DB --> Q[Redis and RQ worker]
    Q --> V[Review and changed-line validation]
    V --> D[Dashboard history]
    V -. Opt-in only .-> C[GitHub review comments]
```

The API persists the job before acknowledging it. Before posting, the worker rechecks both pull request commits and records validated findings and a receipt marker. If GitHub may have received the post but did not return a usable response, **Recheck GitHub** looks for the existing review without posting again.

**Stack:** Python, FastAPI, React, TypeScript, PostgreSQL, Redis/RQ, Docker, and GitHub App APIs.

## Explain a cleanup decision

Run [the offline Python cleanup demo](docs/cleanup.md) on a synthetic before/after
change. It proposes a minimal patch for a newly orphaned helper and shows why a
separate callback registered in a local dispatch table was kept. No model key or
GitHub access is needed.

## Verification and limits

- [GitHub CI](https://github.com/palashmandowara/ai-code-review-agent/actions/runs/48622765661) passed backend, browser, and Docker jobs. Coverage includes 66 backend tests, four browser scenarios, queued reviews, stale commit checks, and receipt-only retries.
- An earlier version was tested on a private PR with a real model and GitHub App through a temporary tunnel. The updated publishing flow passed automated checks with simulated responses; its fresh live rerun is pending. There is no public hosted instance.
- The [six-case model pilot](docs/pilot-results.md) is exploratory. The [evaluation protocol](docs/evaluation.md) distinguishes provisional line matching from human judgments of whether a finding is correct. Neither the pilot nor the synthetic development fixtures justify a general accuracy claim.
- The dashboard uses one shared token. Review history retains submitted source, and model mode sends source to the configured provider. Use trusted repositories and review [security and data handling](docs/security.md) before connecting private code.

## Development

```sh
python -m pip install -e '.[dev]'
python -m ruff check .
python -m pytest -q
cd frontend
npm ci
npm run build
npx playwright install chromium --only-shell
npm run test:e2e
```

[Five-minute demo guide](docs/demo.md) · [Deployment and recovery](docs/deployment.md) · [Evaluation protocol](docs/evaluation.md)

## Review Evidence dashboard

Inspect revision-bound CI evidence and conservative Python cleanup suggestions
alongside the ordinary review. Start with the [local evidence walkthrough](docs/review-evidence.md).
