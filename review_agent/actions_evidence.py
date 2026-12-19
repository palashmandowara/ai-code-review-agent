"""Read-only GitHub Actions evidence for the exact reviewed commit."""
import asyncio
import io
import zipfile
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException

from . import github
from .ci_evidence import LIMIT
from .dashboard_evidence import analyze_bound_bundle, snapshot

MAX_RUNS = 10
MAX_ATTEMPTS = 4


def revision_matches(item, repository, head):
    repo = item.get("repository") or {}
    return item.get("head_sha") == head and str(repo.get("full_name", "")).lower() == repository.lower()


def positive(value):
    return type(value) is int and 0 < value < 10**16


def short(value):
    return value[:200] if isinstance(value, str) else None


def summary(item):
    return {key: short(item.get(key)) for key in
            ("name", "event", "status", "conclusion", "created_at", "updated_at", "run_started_at")}


def run_url(repository, run_id):
    return f"https://github.com/{quote(repository, safe='/')}/actions/runs/{run_id}"


def related_pr(item, number):
    return any(isinstance(pr, dict) and pr.get("number") == number for pr in (item.get("pull_requests") or []))


def failure(exc):
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {401, 403, 404}:
        return HTTPException(502, "GitHub could not read this Actions run. Check installation Actions: Read access.")
    return HTTPException(502, "GitHub Actions is unavailable or did not return usable evidence. Try again.")


async def actions_for_review(run_id: str):
    repository, number, installation, _, head, _ = snapshot(run_id)
    try:
        async with asyncio.timeout(18):
            token = await github.installation_token(installation)
            response = await github.github_request(
                token, "GET", f"/repos/{repository}/actions/runs",
                params={"head_sha": head, "per_page": MAX_RUNS},
            )
            payload = response.json()
            runs = []
            for item in payload["workflow_runs"][:MAX_RUNS]:
                if revision_matches(item, repository, head) and positive(item.get("id")):
                    identifier = item["id"]
                    runs.append({**summary(item), "id": identifier, "url": run_url(repository, identifier),
                                 "linked_pr": related_pr(item, number), "attempt": item.get("run_attempt")})
            count = payload.get("total_count", 0)
            return {"head": head, "runs": runs, "truncated": type(count) is int and count > MAX_RUNS}
    except (httpx.HTTPError, KeyError, TypeError, ValueError, TimeoutError, AttributeError) as exc:
        raise failure(exc) from None


async def attempts_for_review(run_id: str, workflow_id: int):
    if not positive(workflow_id):
        raise HTTPException(404, "Invalid workflow run.")
    repository, number, installation, _, head, _ = snapshot(run_id)
    try:
        async with asyncio.timeout(25):
            token = await github.installation_token(installation)
            prefix = f"/repos/{repository}/actions/runs/{workflow_id}"
            run = (await github.github_request(token, "GET", prefix)).json()
            if run.get("id") != workflow_id or not revision_matches(run, repository, head):
                raise HTTPException(409, "That workflow run does not match this repository and reviewed commit.")
            latest = run.get("run_attempt")
            if not positive(latest):
                raise ValueError("No attempt number")
            newest = list(range(latest, max(0, latest - MAX_ATTEMPTS), -1))
            results = []
            unavailable = []
            for attempt in newest:
                try:
                    item = run if attempt == latest else (
                        await github.github_request(token, "GET", f"{prefix}/attempts/{attempt}")
                    ).json()
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in {404, 410}:
                        unavailable.append(attempt)
                        continue
                    raise
                if (item.get("id") != workflow_id or not revision_matches(item, repository, head)
                        or item.get("run_attempt") != attempt):
                    unavailable.append(attempt)
                    continue
                results.append({**summary(item), "attempt": attempt,
                                "url": f"{run_url(repository, workflow_id)}/attempts/{attempt}"})
            return {"head": head, "id": workflow_id, "name": short(run.get("name")),
                    "linked_pr": related_pr(run, number), "attempts": results,
                    "unavailable": unavailable, "truncated": latest > MAX_ATTEMPTS}
    except (httpx.HTTPError, KeyError, TypeError, ValueError, TimeoutError, AttributeError) as exc:
        raise failure(exc) from None


ARTIFACT_NAME = "review-agent-ci-evidence"
ARCHIVE_LIMIT = LIMIT + 65_536


def archive_payload(raw):
    if len(raw) > ARCHIVE_LIMIT:
        raise ValueError("Archive too large")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) != 1 or entries[0].filename != "evidence.json" or entries[0].file_size > LIMIT:
            raise ValueError("The artifact must contain one evidence.json file under 2 MB.")
        with archive.open(entries[0]) as stream:
            body = stream.read(LIMIT + 1)
        if len(body) > LIMIT:
            raise ValueError("Evidence exceeds 2 MB.")
        return body


async def fetch_archive(token, repository, artifact):
    """Send the installation token to GitHub only; never forward it to storage."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
        url = f"https://api.github.com/repos/{quote(repository, safe='/')}/actions/artifacts/{artifact}/zip"
        async with client.stream("GET", url, headers={"Authorization": f"Bearer {token}"}) as response:
            if response.status_code != 302:
                response.raise_for_status()
                raise ValueError("Unexpected GitHub storage response")
            storage = response.headers["Location"]
        parsed = urlsplit(storage)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
                or parsed.port not in {None, 443} or
                not host.endswith((".blob.core.windows.net", ".actions.githubusercontent.com"))):
            raise ValueError("GitHub returned an unsupported artifact storage origin")
        chunks = bytearray()
        async with client.stream("GET", storage) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                if len(chunks) + len(chunk) > ARCHIVE_LIMIT:
                    raise ValueError("Archive too large")
                chunks.extend(chunk)
        return chunks


async def artifact_for_review(run_id: str, workflow_id: int):
    if not positive(workflow_id):
        raise HTTPException(404, "Invalid workflow run.")
    repository, number, installation, base, head, _ = snapshot(run_id)
    try:
        async with asyncio.timeout(25):
            token = await github.installation_token(installation)
            prefix = f"/repos/{repository}/actions/runs/{workflow_id}"
            run = (await github.github_request(token, "GET", prefix)).json()
            if run.get("id") != workflow_id or not revision_matches(run, repository, head):
                raise HTTPException(409, "That workflow run does not match this repository and reviewed commit.")
            payload = (await github.github_request(token, "GET", f"{prefix}/artifacts",
                                                   params={"name": ARTIFACT_NAME, "per_page": 10})).json()
            artifacts = [a for a in payload["artifacts"]
                         if a.get("name") == ARTIFACT_NAME and a.get("expired") is False]
            if len(artifacts) != 1 or payload.get("total_count", 0) > 10:
                raise HTTPException(404 if not artifacts else 409,
                                    "Expected one unexpired review-agent-ci-evidence artifact on this run.")
            artifact = artifacts[0]
            if not positive(artifact.get("id")) or not positive(artifact.get("size_in_bytes")):
                raise ValueError("Invalid artifact metadata")
            if artifact["size_in_bytes"] > ARCHIVE_LIMIT:
                raise ValueError("Archive too large")
            body = archive_payload(await fetch_archive(token, repository, artifact["id"]))
            return {**analyze_bound_bundle(body, repository, number, base, head),
                    "artifact_source": {"workflow_id": workflow_id, "artifact_id": artifact["id"],
                                        "url": run_url(repository, workflow_id)}}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, ValueError):
        raise HTTPException(422, "Could not read the expected evidence.json from the GitHub artifact.") from None
    except (httpx.HTTPError, KeyError, TypeError, TimeoutError, AttributeError) as exc:
        raise failure(exc) from None
