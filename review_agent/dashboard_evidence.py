"""Read-only evidence in an authenticated dashboard review."""
import asyncio
import base64
import binascii
import json
import re
from urllib.parse import quote

import httpx
from fastapi import HTTPException, Request

from . import github
from .ci_evidence import LIMIT, SHA, analyze
from .cleanup import PATH, inspect_file
from .core import changed_lines
from .storage import ReviewRun, session_factory

MAX_FILES = 5
SOURCE_LIMIT = 30_000


def snapshot(run_id):
    if not re.fullmatch(r"github-[1-9][0-9]{0,17}", run_id):
        raise HTTPException(404, "A GitHub review with pinned revisions is required.")
    with session_factory()() as db:
        run = db.get(ReviewRun, int(run_id.split("-")[1]))
        if run is None:
            raise HTTPException(404, "Review not found.")
        metadata = run.model_metadata or {}
        base = metadata.get("base_sha")
        if (run.status != "completed" or not isinstance(base, str) or not SHA.fullmatch(base)
                or not SHA.fullmatch(run.head_sha) or base == run.head_sha):
            raise HTTPException(409, "A completed review with distinct pinned revisions is required.")
        return (run.repository, run.pr_number, run.installation_id, base, run.head_sha, metadata.get("diff", ""))


async def ci_for_review(run_id: str, request: Request):
    repository, number, _, base, head, _ = snapshot(run_id)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > LIMIT:
            raise HTTPException(413, "Evidence exceeds 2 MB.")
        body.extend(chunk)
    return analyze_bound_bundle(body, repository, number, base, head)


def analyze_bound_bundle(body, repository, number, base, head):
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON evidence object.")
        if (data.get("repository") != repository or type(data.get("pr_number")) is not int
                or data["pr_number"] != number or data.get("base") != base or data.get("head") != head):
            raise HTTPException(409, "Evidence does not match this repository, PR, and reviewed revisions.")
        return analyze(data)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, str(exc)) from None


def allowed_path(path):
    return bool(PATH.fullmatch(path)) and not (set(path.split("/")) & {"", ".", "..", "generated", "migrations"})


async def read_source(token, repository, name, sha):
    try:
        endpoint = f"/repos/{repository}/contents/{quote(name, safe='/')}"
        response = await github.github_request(token, "GET", endpoint, params={"ref": sha})
        item = response.json()
        content = item.get("content", "")
        if (item.get("type") != "file" or item.get("encoding") != "base64"
                or not isinstance(content, str) or len(content) > 42_000):
            return None
        raw = base64.b64decode("".join(content.splitlines()), validate=True)
        return raw.decode("utf-8") if len(raw) <= SOURCE_LIMIT else None
    except (ValueError, binascii.Error, AttributeError):
        return None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise


async def cleanup_for_review(run_id: str):
    repository, _, installation, base, head, diff = snapshot(run_id)
    paths = sorted(name for name in changed_lines(diff or "") if name.endswith(".py"))
    bounded = [name for name in paths if allowed_path(name)][:MAX_FILES]
    report = {"base": base, "head": head, "files_analyzed": 0, "skipped": len(paths),
              "candidates": [], "retained": [], "withheld_details": [], "withheld": 0}
    if not bounded:
        return report
    try:
        async with asyncio.timeout(25):
            token = await github.installation_token(installation)
            for name in bounded:
                left = await read_source(token, repository, name, base)
                right = await read_source(token, repository, name, head)
                if left is None or right is None:
                    continue
                result = inspect_file(name, left, right)
                report["files_analyzed"] += 1
                report["skipped"] -= 1
                report["withheld"] += result["withheld"]
                for key in ("candidates", "retained", "withheld_details"):
                    report[key].extend(result.get(key, []))
    except (httpx.HTTPError, KeyError, ValueError, TimeoutError):
        raise HTTPException(502, "Could not read the pinned source from GitHub. Check installation access.") from None
    return report
