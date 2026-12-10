"""GitHub App authentication, diff retrieval, and review publication."""
import asyncio
import base64
import os
import time
from urllib.parse import quote
from uuid import uuid4

import httpx
import jwt


async def installation_token(installation_id: int) -> str:
    private_key = os.environ["GITHUB_PRIVATE_KEY"].replace("\\n", "\n")
    now = int(time.time())
    bearer = jwt.encode({"iat": now - 60, "exp": now + 540, "iss": os.environ["GITHUB_APP_ID"]},
                        private_key, algorithm="RS256")
    async with httpx.AsyncClient(timeout=25, base_url="https://api.github.com") as client:
        response = await client.post(f"/app/installations/{installation_id}/access_tokens",
            headers={"Authorization": f"Bearer {bearer}", "Accept": "application/vnd.github+json"})
        response.raise_for_status()
        return response.json()["token"]


async def github_request(token: str, method: str, path: str, **kwargs):
    async with httpx.AsyncClient(timeout=30, base_url="https://api.github.com") as client:
        response = await client.request(method, path, headers={"Authorization": f"Bearer {token}",
            "Accept": kwargs.pop("accept", "application/vnd.github+json")}, **kwargs)
        response.raise_for_status()
        return response


async def repository_context(token: str, repository: str, sha: str, diff: str, analyze: bool = True) -> tuple[str, str]:
    """Fetch bounded changed files and related tests/modules pinned to the PR SHA."""
    from .core import changed_lines

    snippets = []
    diagnostics = []
    changed = [name for name in changed_lines(diff) if name.endswith((".py", ".js", ".ts"))][:12]
    related = []
    if changed:
        tree = (await github_request(token, "GET", f"/repos/{repository}/git/trees/{sha}",
            params={"recursive": "1"})).json()
        stems = {name.rsplit("/", 1)[-1].rsplit(".", 1)[0].removeprefix("test_") for name in changed}
        for entry in tree.get("tree", []):
            name = entry.get("path", "")
            if (entry.get("type") == "blob" and name not in changed and entry.get("size", 999999) <= 16000
                and name.endswith((".py", ".js", ".ts"))
                and any(stem in name.rsplit("/", 1)[-1] for stem in stems if len(stem) >= 3)):
                related.append(name)
            if len(related) >= 6:
                break
    for name in changed + related:
        if not name.endswith((".py", ".js", ".ts")):
            continue
        path = f"/repos/{repository}/contents/{quote(name, safe='/')}"
        response = await github_request(token, "GET", path, params={"ref": sha})
        item = response.json()
        if item.get("type") != "file" or item.get("size", 0) > 16000:
            continue
        content = base64.b64decode(item["content"]).decode("utf-8", errors="replace")
        snippets.append(f"FILE {name}\n{content[:3000]}")
        if analyze and name in changed and name.endswith(".py"):
            try:
                proc = await asyncio.create_subprocess_exec("ruff", "check", "--output-format", "json",
                    "--isolated", "--no-cache", "--stdin-filename", name, "-", stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    stdout, _ = await asyncio.wait_for(proc.communicate(content.encode()), timeout=15)
                except (TimeoutError, asyncio.CancelledError):
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    await proc.communicate()
                    raise
                if proc.returncode in {0, 1}:
                    diagnostics.append(stdout.decode(errors="replace")[:1500])
                else:
                    diagnostics.append("Analyzer unavailable")
            except (TimeoutError, FileNotFoundError):
                diagnostics.append("Analyzer unavailable")
    return "\n".join(snippets)[:12000], "\n".join(diagnostics)[:4000]


async def review_exists(token: str, path: str, marker: str) -> bool:
    for page in range(1, 6):
        reviews = (await github_request(token, "GET", f"{path}/reviews",
            params={"per_page": 100, "page": page})).json()
        if any(marker in (item.get("body") or "") for item in reviews):
            return True
        if len(reviews) < 100:
            break
    return False


class PublicationUnconfirmed(Exception):
    """The remote effect may already have happened. Retrying must be read-only."""


def pull_snapshot(pr):
    return (pr.get("base") or {}).get("sha"), (pr.get("head") or {}).get("sha")


def safe_review_text(value: str) -> str:
    # Prevent reviewer-provided Markdown from rendering as images, tags or mentions.
    chars = str.maketrans({"@": "＠", "&": "&amp;", "<": "&lt;", ">": "&gt;",
                           "[": "&#91;", "]": "&#93;", "`": "&#96;", "*": "&#42;",
                           "_": "&#95;", "\\": "&#92;", "#": "&#35;", "!": "&#33;", "~": "&#126;"})
    return " ".join(value.split()).translate(chars)


def review_comments(findings):
    first_ten = sorted(findings, key=lambda f: (
        {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(f.severity.lower(), 4),
        f.file_path, f.line_start, f.title))[:10]
    return [{"path": f.file_path, "line": f.line_start, "side": "RIGHT",
             "body": f"**{safe_review_text(f.title)}** ({safe_review_text(f.severity)})"
                     f"\n\n{safe_review_text(f.explanation)}\n\nEvidence: {safe_review_text(f.evidence)}"}
            for f in first_ten]


def confirmed_review_id(item, sha):
    rid = item.get("id")
    if type(rid) is int and rid > 0 and item.get("commit_id") == sha:
        return rid
    return None


async def find_publication_receipt(token: str, path: str, marker: str, sha: str) -> int | None:
    for page in range(1, 6):
        reviews = (await github_request(token, "GET", f"{path}/reviews",
            params={"per_page": 100, "page": page})).json()
        for item in reviews:
            if (marker == (item.get("body") or "").strip()
                    and (item.get("user") or {}).get("type") == "Bot"
                    and item.get("state") in {"COMMENTED", "DISMISSED"}):
                rid = confirmed_review_id(item, sha)
                if rid:
                    return rid
        if len(reviews) < 100:
            break
    return None


def process_pull_request(run_id: int):
    """Worker entry point; persist validated findings and intent before any comment."""
    from .core import review
    from .storage import ReviewRun, StoredFinding, session_factory

    with session_factory()() as db:
        run = db.get(ReviewRun, run_id)
        if not run or run.status in {"completed", "stale", "skipped"}:
            return
        previous = run.model_metadata or {}
        run.status = "running"
        run.error = None
        db.commit()
        started = time.monotonic()
        try:
            token = asyncio.run(installation_token(run.installation_id))
            pr_path = f"/repos/{run.repository}/pulls/{run.pr_number}"
            if previous.get("_publication_marker"):
                # We may have crashed after GitHub accepted a review. No retry posts again.
                rid = asyncio.run(find_publication_receipt(
                    token, pr_path, previous["_publication_marker"], run.head_sha))
                if rid is None:
                    raise PublicationUnconfirmed()
                run.model_metadata = {**previous, "publication": "confirmed", "github_review_id": rid}
                run.status = "completed"
                return
            mode = os.getenv("GITHUB_PUBLICATION_MODE", "report-only")
            if mode not in {"report-only", "comment"}:
                raise ValueError("Invalid GITHUB_PUBLICATION_MODE")
            pr = asyncio.run(github_request(token, "GET", pr_path)).json()
            base_sha, head_sha = pull_snapshot(pr)
            if head_sha != run.head_sha or pr.get("state") != "open":
                run.status = "stale"
                return
            if not base_sha:
                raise ValueError("GitHub pull request has no base commit")
            diff = asyncio.run(github_request(token, "GET", pr_path,
                accept="application/vnd.github.diff")).text
            if len(diff) > 30000:
                run.status = "skipped"
                run.model_metadata = {"reason": "Diff exceeds 30,000 characters"}
                return
            context, diagnostics = "", ""
            if run.approach != "plain":
                context, diagnostics = asyncio.run(repository_context(token, run.repository,
                    run.head_sha, diff, analyze=run.approach == "tool"))
            metadata = {}
            findings = asyncio.run(review(diff, run.approach, context=context,
                diagnostics=diagnostics, metadata=metadata))
            current = asyncio.run(github_request(token, "GET", pr_path)).json()
            if pull_snapshot(current) != (base_sha, head_sha) or current.get("state") != "open":
                run.status = "stale"
                return
            publication = "report_only" if mode == "report-only" else "no_findings"
            # Older workers did not persist an intent marker. Previously saved diffs
            # from failed runs are not safe to automatically publish after upgrading.
            legacy = "diff" in previous
            if legacy:
                publication = "legacy_unverified"
            for finding in findings:
                db.add(StoredFinding(run_id=run.id, data=finding.model_dump()))
            result = {**metadata, "diff": diff, "base_sha": base_sha, "publication": publication}
            if mode == "comment" and findings and not legacy:
                marker = f"<!-- review-agent-receipt:{uuid4().hex} -->"
                comments = review_comments(findings)
                run.model_metadata = {**result, "_publication_marker": marker,
                                      "publication": "unconfirmed", "comment_count": len(comments)}
                db.commit()
                response = asyncio.run(github_request(token, "POST", f"{pr_path}/reviews", json={
                    "commit_id": run.head_sha, "event": "COMMENT", "body": marker,
                    "comments": comments}))
                rid = confirmed_review_id(response.json(), run.head_sha)
                if rid is None:
                    raise PublicationUnconfirmed()
                run.model_metadata = {**run.model_metadata, "publication": "confirmed",
                                      "github_review_id": rid}
            else:
                run.model_metadata = result
            run.status = "completed"
        except Exception as exc:
            db.rollback()
            run = db.get(ReviewRun, run_id)
            run.status = "failed"
            run.error = type(exc).__name__
            raise
        finally:
            run.duration_ms = int((time.monotonic() - started) * 1000)
            db.commit()
