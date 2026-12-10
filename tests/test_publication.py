from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from review_agent import core, github, storage
from review_agent.api import app

DIFF = "diff --git a/report.py b/report.py\n--- a/report.py\n+++ b/report.py\n@@ -1 +1 @@\n-before\n+after\n"
FINDING = core.Finding(file_path="report.py", line_start=1, line_end=1, title="Incorrect total", severity="medium",
                       category="correctness", explanation="The total is incorrect.", evidence="after")


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'review.db'}")
    monkeypatch.setenv("DASHBOARD_TOKEN", "local-test-token")
    monkeypatch.delenv("GITHUB_PUBLICATION_MODE", raising=False)
    sessions = storage.session_factory()
    with sessions() as db:
        run = storage.ReviewRun(delivery_id="test", installation_id=10, repository="owner/repo",
                                pr_number=1, head_sha="h" * 40, approach="plain", status="queued")
        db.add(run)
        db.commit()
        run_id = run.id
    class Fake:
        repo_calls = 0
        model_calls = 0
        base_moved = False
        lose_response = False
        receipt_visible = False

        def __init__(self):
            self.posts = []

        async def token(self, _):
            return "fake-token"

        async def request(self, _token, method, path, **kwargs):
            if method == "POST":
                payload = kwargs["json"]
                with sessions() as db:
                    saved = db.get(storage.ReviewRun, run_id)
                    assert saved.model_metadata["publication"] == "unconfirmed"
                    assert saved.model_metadata["_publication_marker"] == payload["body"]
                    assert len(saved.findings) == 1
                self.posts.append(payload)
                if self.lose_response:
                    raise httpx.ReadTimeout("simulated lost acknowledgement")
                return SimpleNamespace(json=lambda: {"id": 91, "commit_id": "h" * 40})
            if path.endswith("/reviews"):
                return SimpleNamespace(json=lambda: [{
                    "id": 91, "commit_id": "h" * 40, "state": "COMMENTED", "user": {"type": "Bot"},
                    "body": self.posts[0]["body"],
                }] if self.receipt_visible else [])
            if kwargs.get("accept") == "application/vnd.github.diff":
                return SimpleNamespace(text=DIFF)
            self.repo_calls += 1
            base = "b" if self.base_moved and self.repo_calls > 1 else "a"
            return SimpleNamespace(json=lambda: {
                "head": {"sha": "h" * 40}, "base": {"sha": base * 40}, "state": "open"})

        async def review(self, *args, **kwargs):
            self.model_calls += 1
            return [FINDING]

    fake = Fake()
    monkeypatch.setattr(github, "installation_token", fake.token)
    monkeypatch.setattr(github, "github_request", fake.request)
    monkeypatch.setattr(core, "review", fake.review)
    return fake, sessions, run_id


def test_app_defaults_to_dashboard_only(service):
    fake, sessions, run_id = service
    github.process_pull_request(run_id)
    with sessions() as db:
        run = db.get(storage.ReviewRun, run_id)
        assert run.status == "completed"
        assert run.model_metadata["publication"] == "report_only"
        assert len(run.findings) == 1
    assert not fake.posts


def test_app_stops_if_only_the_base_changes(service, monkeypatch):
    fake, sessions, run_id = service
    monkeypatch.setenv("GITHUB_PUBLICATION_MODE", "comment")
    fake.base_moved = True
    github.process_pull_request(run_id)
    with sessions() as db:
        assert db.get(storage.ReviewRun, run_id).status == "stale"
    assert not fake.posts


def test_uncertain_post_recovery_never_posts_twice(service, monkeypatch):
    fake, sessions, run_id = service
    monkeypatch.setenv("GITHUB_PUBLICATION_MODE", "comment")
    fake.lose_response = True
    with pytest.raises(httpx.ReadTimeout):
        github.process_pull_request(run_id)
    client = TestClient(app)
    ref = f"/api/dashboard/runs/github-{run_id}"
    headers = {"Authorization": "Bearer local-test-token"}
    detail = client.get(ref, headers=headers).json()
    assert detail["status"] == "failed"
    assert detail["metadata"]["publication"] == "unconfirmed"
    assert "_publication_marker" not in detail["metadata"]
    assert len(detail["findings"]) == 1
    assert "will not post again" in detail["error"]
    assert client.post(ref + "/retry", headers=headers).status_code == 202
    with pytest.raises(github.PublicationUnconfirmed):
        github.process_pull_request(run_id)
    fake.receipt_visible = True
    github.process_pull_request(run_id)
    with sessions() as db:
        run = db.get(storage.ReviewRun, run_id)
        assert run.status == "completed"
        assert run.error is None
        assert run.model_metadata["publication"] == "confirmed"
        assert run.model_metadata["github_review_id"] == 91
        assert len(run.findings) == 1
    assert len(fake.posts) == 1
    assert fake.model_calls == 1


def test_comments_are_bounded_sorted_and_plain():
    medium = FINDING.model_copy(update={"title": "@example [text] <tag>"})
    high = FINDING.model_copy(update={"severity": "high", "title": "Review first"})
    comments = github.review_comments([medium] * 12 + [high])
    assert len(comments) == 10
    assert "Review first" in comments[0]["body"]
    assert "@example" not in comments[1]["body"]
    assert "[text]" not in comments[1]["body"]
    assert "<tag>" not in comments[1]["body"]
