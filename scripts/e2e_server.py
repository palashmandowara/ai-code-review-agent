"""Disposable browser harness: real API/RQ SimpleWorker, in-memory Redis, demo model."""
import base64
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    with tempfile.TemporaryDirectory(prefix="review-e2e-") as directory:
        os.environ.update(DATABASE_URL=f"sqlite:///{directory}/reviews.db",
                          DASHBOARD_TOKEN="browser-test-token", REVIEW_MODE="demo")
        import fakeredis
        import uvicorn
        from rq import Queue, SimpleWorker

        from review_agent import api, github, jobs
        from review_agent.evidence_demo import BASE, HEAD
        from review_agent.storage import ReviewRun, session_factory

        async def fixture_token(installation_id):
            assert installation_id == 42
            return "fixture"

        async def fixture_request(token, method, path, params):
            assert token == "fixture" and method == "GET"
            assert path == "/repos/demo/checkout/contents/checkout.py"
            ref = {BASE: "base", HEAD: "head"}[params["ref"]]
            raw = (ROOT / "review_agent" / "fixtures" / f"checkout.{ref}.txt").read_bytes()

            class Response:
                def json(self):
                    return {"type": "file", "encoding": "base64", "content": base64.b64encode(raw).decode()}

            return Response()

        github.installation_token = fixture_token
        github.github_request = fixture_request

        redis = fakeredis.FakeRedis()
        jobs.connection = lambda: redis
        api.connection = lambda: redis
        with session_factory()() as db:
            db.add(ReviewRun(delivery_id="e2e-evidence", repository="demo/checkout", installation_id=42,
                             pr_number=22, head_sha=HEAD, approach="plain", status="completed",
                             model_metadata={"base_sha": BASE, "publication": "report_only",
                                             "diff": "diff --git a/checkout.py b/checkout.py\n"
                                                     "--- a/checkout.py\n+++ b/checkout.py\n"
                                                     "@@ -9 +9 @@\n-    old()\n+    new()\n"}))
            db.commit()
        server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=8765, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        queue = Queue("reviews", connection=redis)
        logging.getLogger("rq.worker").setLevel(logging.WARNING)
        while True:
            jobs.dispatch_once()
            if queue.count:
                SimpleWorker([queue], connection=redis).work(burst=True, logging_level="WARNING")
            time.sleep(0.2)


if __name__ == "__main__":
    main()
