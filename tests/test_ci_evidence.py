import base64
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient

from review_agent.api import app
from review_agent.ci_evidence import LIMIT, analyze, baseline
from review_agent.evidence_demo import BASE, HEAD, scenario
from review_agent.storage import ReviewRun, session_factory

AUTH = {"Authorization": "Bearer evidence-test"}
ROUTE = "/api/dashboard"
DIFF = "diff --git a/checkout.py b/checkout.py\n--- a/checkout.py\n+++ b/checkout.py\n@@ -9 +9 @@\n-old()\n+new()\n"


@pytest.mark.parametrize(("sample", "expected", "naive"), [
    ("changed", "environment_difference", True), ("match", "flake_evidence", True),
    ("missing", "unknown", True), ("regression", "regression_evidence", False),
    ("stable", "stable", False), ("timeout", "unknown", False),
    ("mixed-base", "unknown", False), ("different-error", "unknown", False),
])
def test_labeled_suite(sample, expected, naive):
    sample = scenario(sample)
    assert analyze(sample)["classification"] == expected
    assert baseline(sample) is naive


def test_conflicting_duplicate_rejected_and_identical_duplicate_collapsed():
    data = scenario("regression")
    data["attempts"].append(data["attempts"][0].copy())
    assert len(analyze(data)["attempts"]) == 4
    data["attempts"][-1]["outcome"] = "fail"
    with pytest.raises(ValueError, match="conflicting"):
        analyze(data)


def test_missing_environment_never_equates_two_unknowns():
    data = scenario("match")
    for attempt in data["attempts"]:
        attempt["environment"].pop("runner", None)
    actual = analyze(data)
    assert actual["classification"] == "unknown"
    assert actual["head_comparisons"][0]["missing"] == ["runner"]


def test_comparison_is_order_independent_and_counts_all_pairs():
    data = scenario("changed")
    original = data["attempts"]
    for i in range(20):
        data["attempts"] += [{**original[0], "id": f"failed-{i}"}, {**original[1], "id": f"passed-{i}"}]
    pair = scenario("match")["attempts"][1]
    data["attempts"].append({**pair, "id": "zz-last"})
    result = analyze(data)
    assert result["classification"] == "flake_evidence"
    assert result["comparison_count"] == 462
    assert len(result["head_comparisons"]) == 12
    data["attempts"].reverse()
    assert analyze(data) == result


@pytest.fixture
def client_run(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/evidence.db")
    monkeypatch.setenv("DASHBOARD_TOKEN", "evidence-test")
    with session_factory()() as db:
        row = ReviewRun(delivery_id="evidence", repository="owner/example", installation_id=42, pr_number=8,
                        head_sha=HEAD, approach="plain", status="completed",
                        model_metadata={"base_sha": BASE, "diff": DIFF})
        db.add(row)
        db.commit()
        return TestClient(app), f"{ROUTE}/runs/github-{row.id}"


def test_evidence_api_requires_auth_and_binds_repository_number_and_revisions(client_run):
    client, route = client_run
    route += "/ci-evidence"
    payload = {**scenario("changed"), "repository": "owner/example", "pr_number": 8}
    assert client.post(route, json=payload).status_code == 401
    assert client.post(route, headers=AUTH, content=b"x" * (LIMIT + 1)).status_code == 413
    assert client.post(route, headers=AUTH, content="no").status_code == 422
    for wrong in [{"repository": "different/repo"}, {"pr_number": 9}, {"head": "c" * 40}, {"base": None}]:
        assert client.post(route, headers=AUTH, json={**payload, **wrong}).status_code == 409
    result = client.post(route, headers=AUTH, json=payload)
    assert result.status_code == 200
    assert result.json()["head_comparisons"][0]["changed"] == ["runner"]


def test_cleanup_fetches_both_pinned_sources_and_does_not_write(client_run, monkeypatch):
    client, route = client_run
    reads = []
    fixture = files("review_agent").joinpath("fixtures")

    async def token(installation_id):
        assert installation_id == 42
        return "fixture-token"

    async def request(token, method, path, params):
        assert method == "GET"
        assert path == "/repos/owner/example/contents/checkout.py"
        reads.append(params["ref"])
        ref = "base" if params["ref"] == BASE else "head"
        blob = fixture.joinpath(f"checkout.{ref}.txt").read_bytes()

        class Response:
            def json(self):
                return {"type": "file", "encoding": "base64", "content": base64.b64encode(blob).decode()}

        return Response()

    monkeypatch.setattr("review_agent.github.installation_token", token)
    monkeypatch.setattr("review_agent.github.github_request", request)
    assert client.get(route + "/cleanup").status_code == 401
    report = client.get(route + "/cleanup", headers=AUTH).json()
    assert reads == [BASE, HEAD]
    assert [x["symbol"] for x in report["candidates"]] == ["checkout._legacy_fee"]
    assert "patch" not in report["retained"][0]
    assert report["retained"][0]["symbol"] == "checkout._apply_discount"


def test_evidence_lab_uses_real_cleanup_engine(client_run):
    client, _ = client_run
    body = client.get(ROUTE + "/evidence/demo", headers=AUTH).json()
    assert body["ci"]["classification"] == "environment_difference"
    assert body["cleanup"]["candidates"][0]["before"][0]["line"] == 9
