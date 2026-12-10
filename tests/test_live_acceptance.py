from argparse import Namespace
from types import SimpleNamespace

import pytest

from review_agent import live_acceptance as live

REPO = "sandbox/private-example"
HEAD = "a" * 40


def draft():
    repo = {"full_name": REPO, "private": True}
    return {"state": "open", "draft": True, "changed_files": 1,
            "base": {"repo": repo}, "head": {"repo": repo, "sha": HEAD}}


def files():
    return [{"filename": live.FIXTURE_PATH, "status": "added", "patch": "+    " + live.BAD_RETURN}]


def detail(mode="report_only", model="real-model-example"):
    return {"findings": [{"file_path": live.FIXTURE_PATH, "line_start": 6,
                          "title": "Multiply the unit price by quantity"}],
            "metadata": {"model": model, "publication": mode, "github_review_id": 9}}


def test_refuses_public_or_unrelated_pr():
    target = draft()
    target["base"]["repo"]["private"] = False
    with pytest.raises(live.AcceptanceError, match="private"):
        live.check_fixture(REPO, target, files())
    with pytest.raises(live.AcceptanceError, match="synthetic"):
        live.check_fixture(REPO, draft(), [*files(), *files()])


def test_rejects_demo_model_and_wrong_publication():
    with pytest.raises(live.AcceptanceError, match="real-model"):
        live.run_checks(detail(model="offline-demo-rule"), False)
    with pytest.raises(live.AcceptanceError, match="publication"):
        live.run_checks(detail(mode="confirmed"), False)


@pytest.mark.asyncio
@pytest.mark.parametrize("expect_comment", [False, True])
async def test_acceptance_pins_commit_and_validates_both_modes(monkeypatch, expect_comment):
    for key in ("DASHBOARD_TOKEN", "GITHUB_APP_ID", "GITHUB_PRIVATE_KEY", "GITHUB_WEBHOOK_SECRET", "LLM_API_KEY"):
        monkeypatch.setenv(key, "test-fixture")
    monkeypatch.setenv("REVIEW_MODE", "model")
    monkeypatch.setenv("GITHUB_PUBLICATION_MODE", "comment" if expect_comment else "report-only")
    mode = "confirmed" if expect_comment else "report_only"
    get_paths = []

    def response(data):
        return SimpleNamespace(json=lambda: data, raise_for_status=lambda: None)

    async def token(_):
        return "test"

    async def github(_token, method, path, **kwargs):
        assert method == "GET"
        if path.endswith("/files"):
            return response(files())
        if path.endswith("/comments"):
            return response([{"path": live.FIXTURE_PATH, "line": 6}])
        if path.endswith("/reviews/9"):
            return response({"commit_id": HEAD, "state": "COMMENTED", "user": {"type": "Bot"}})
        if path.endswith("/reviews"):
            return response([])
        return response(draft())

    class Local:
        def __init__(self, **kwargs):
            assert kwargs["base_url"] == "http://127.0.0.1:8000"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def get(self, path, **kwargs):
            get_paths.append(path)
            if path == "/api/dashboard/runs":
                url = f"https://github.com/{REPO}/pull/3"
                return response([{"url": None}, {"url": url, "head_sha": "old", "id": "wrong", "status": "completed"},
                                 {"url": url, "head_sha": HEAD, "id": "github-5", "status": "completed"}])
            return response(detail(mode))

    monkeypatch.setattr(live, "installation_token", token)
    monkeypatch.setattr(live, "github_request", github)
    monkeypatch.setattr(live.httpx, "AsyncClient", Local)
    result = await live.accept(Namespace(repository=REPO, pr=3, installation_id=7, port=8000,
                                         expect_comment=expect_comment, submit_local=False, wait=1))
    assert result["head_sha"] == HEAD and result["publication"] == mode
    assert get_paths[-1] == "/api/dashboard/runs/github-5"
