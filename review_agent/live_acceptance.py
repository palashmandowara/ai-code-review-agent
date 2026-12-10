"""Verify a private synthetic GitHub draft through the configured App and real model."""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from uuid import uuid4

import httpx

from .github import github_request, installation_token

FIXTURE_PATH = "acceptance/invoice_total.py"
FIXTURE_LINE = 6
BAD_RETURN = "return unit_price_cents + quantity"


class AcceptanceError(Exception):
    """A controlled acceptance failure that is safe to print."""


def check_fixture(repo, pr, files):
    if (pr.get("state") != "open" or pr.get("draft") is not True
            or pr["head"]["repo"]["full_name"].lower() != repo.lower()
            or pr["base"]["repo"]["full_name"].lower() != repo.lower()
            or pr["base"]["repo"].get("private") is not True):
        raise AcceptanceError("Use an open draft in the same private test repository.")
    if (len(files) != 1 or pr.get("changed_files") != 1
            or files[0].get("filename") != FIXTURE_PATH or files[0].get("status") != "added"
            or not any(row.strip() == "+" + "    " + BAD_RETURN
                       for row in files[0].get("patch", "").splitlines())):
        raise AcceptanceError("Expected the isolated synthetic invoice fixture as the only changed file.")


def invoice_finding(findings):
    for finding in findings:
        if finding.get("file_path") != FIXTURE_PATH or finding.get("line_start") != FIXTURE_LINE:
            continue
        explanation = " ".join(str(finding.get(field) or "").lower()
                               for field in ("title", "explanation", "suggested_fix"))
        if re.search(r"multipli|multiply|product|unit_price_cents\s*\*\s*quantity", explanation):
            return True
    return False


def run_checks(run, expect_comment):
    meta = run.get("metadata", {})
    model = meta.get("model")
    if not isinstance(model, str) or not model or model == "offline-demo-rule":
        raise AcceptanceError("The completed run does not show evidence of real-model use.")
    if not invoice_finding(run.get("findings", [])):
        raise AcceptanceError("The model did not identify multiplication on the fixture return line.")
    expected = "confirmed" if expect_comment else "report_only"
    if meta.get("publication") != expected:
        raise AcceptanceError("Dashboard publication status does not match the requested acceptance mode.")
    return model, meta.get("github_review_id")


async def accept(args):
    if os.getenv("REVIEW_MODE") != "model" or not os.getenv("LLM_API_KEY"):
        raise AcceptanceError("Set REVIEW_MODE=model and the provider key in the app environment first.")
    required = ["DASHBOARD_TOKEN", "GITHUB_APP_ID", "GITHUB_PRIVATE_KEY"]
    if args.submit_local:
        required.append("GITHUB_WEBHOOK_SECRET")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise AcceptanceError("Missing app environment settings: " + ", ".join(missing))
    mode = os.getenv("GITHUB_PUBLICATION_MODE", "report-only")
    if mode != ("comment" if args.expect_comment else "report-only"):
        raise AcceptanceError("The app's publication mode does not match the requested test.")
    token = await installation_token(args.installation_id)
    path = f"/repos/{args.repository}/pulls/{args.pr}"
    pr = (await github_request(token, "GET", path)).json()
    files = (await github_request(token, "GET", path + "/files", params={"per_page": 2})).json()
    check_fixture(args.repository, pr, files)
    head = pr["head"]["sha"]
    url = f"https://github.com/{args.repository}/pull/{args.pr}"
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{args.port}", timeout=10, trust_env=False) as local:
        headers = {"Authorization": "Bearer " + os.environ["DASHBOARD_TOKEN"]}
        if args.submit_local:
            body = json.dumps({
                "action": "synchronize", "repository": {"full_name": args.repository},
                "installation": {"id": args.installation_id}, "number": args.pr,
                "pull_request": {"head": {"sha": head}},
            }).encode()
            signature = hmac.new(os.environ["GITHUB_WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
            response = await local.post("/webhooks/github", content=body, headers={
                "X-GitHub-Event": "pull_request", "X-GitHub-Delivery": f"local-acceptance-{uuid4()}",
                "X-Hub-Signature-256": "sha256=" + signature, "Content-Type": "application/json",
            })
            response.raise_for_status()
        deadline = time.monotonic() + args.wait
        while time.monotonic() < deadline:
            response = await local.get("/api/dashboard/runs", headers=headers)
            response.raise_for_status()
            target = next((x for x in response.json() if (x.get("url") or "").lower() == url.lower()
                           and x.get("head_sha") == head), None)
            if target and target["status"] in {"failed", "stale", "skipped"}:
                raise AcceptanceError("The latest matching dashboard run did not complete: " + target["status"])
            if target and target["status"] == "completed":
                response = await local.get("/api/dashboard/runs/" + target["id"], headers=headers)
                response.raise_for_status()
                model, review_id = run_checks(response.json(), args.expect_comment)
                if args.expect_comment:
                    if type(review_id) is not int or review_id <= 0:
                        raise AcceptanceError("The dashboard has no confirmed GitHub review ID.")
                    review_path = f"{path}/reviews/{review_id}"
                    remote = (await github_request(token, "GET", review_path)).json()
                    comments = (await github_request(token, "GET", review_path + "/comments")).json()
                    if (remote.get("commit_id") != head or remote.get("state") != "COMMENTED"
                            or (remote.get("user") or {}).get("type") != "Bot"
                            or not any(comment.get("path") == FIXTURE_PATH and comment.get("line") == FIXTURE_LINE
                                       for comment in comments)):
                        raise AcceptanceError("GitHub did not confirm the expected inline finding on this commit.")
                else:
                    reviews = (await github_request(token, "GET", path + "/reviews",
                                                   params={"per_page": 100})).json()
                    if len(reviews) >= 100 or any((v.get("user") or {}).get("type") == "Bot"
                                                and v.get("commit_id") == head for v in reviews):
                        raise AcceptanceError("The fresh fixture has an unexpected bot review or too many reviews.")
                return {"regression_detected": True, "head_sha": head, "model": model,
                        "publication": "confirmed" if args.expect_comment else "report_only",
                        "review_id": review_id, "trigger": "local_signed_event" if args.submit_local else "observed"}
            await asyncio.sleep(2)
    raise AcceptanceError("No completed dashboard run matched this draft and commit before the deadline.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="Private test repository in owner/name format")
    parser.add_argument("pr", type=int, help="Open draft number")
    parser.add_argument("--installation-id", type=int, required=True)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--wait", type=int, default=180)
    parser.add_argument("--submit-local", action="store_true", help="Submit a signed event to localhost, not GitHub")
    parser.add_argument("--expect-comment", action="store_true", help="Require a real GitHub inline comment")
    args = parser.parse_args()
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository)
            or min(args.installation_id, args.pr) <= 0 or not 1 <= args.port <= 65535 or not 1 <= args.wait <= 900):
        parser.error("Invalid repository, pull request, installation ID, port or wait.")
    try:
        print(json.dumps(asyncio.run(accept(args))))
    except AcceptanceError as exc:
        parser.exit(1, f"Acceptance failed: {exc}\n")
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"Acceptance request failed with HTTP {exc.response.status_code}.\n")
    except (httpx.RequestError, KeyError, ValueError, TypeError) as exc:
        parser.exit(1, f"Acceptance could not verify the integration ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
