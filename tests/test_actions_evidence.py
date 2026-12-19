import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from test_ci_evidence import AUTH, client_run  # noqa: F401

from review_agent.actions_evidence import archive_payload, fetch_archive
from review_agent.evidence_demo import HEAD, scenario


def pack(name, value):
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, value)
    return blob.getvalue()


def mocked_run(**kwargs):
    return {"id": 987, "head_sha": HEAD, "repository": {"full_name": "owner/example"},
            "status": "completed", "conclusion": "success", "name": "CI", "event": "pull_request",
            "run_attempt": 2, "pull_requests": [{"number": 8}], **kwargs}


def test_actions_reads_bound_history_and_artifact(client_run, monkeypatch):  # noqa: F811
    client, prefix = client_run
    calls = []

    async def token(installation):
        assert installation == 42
        return "installation-private"

    async def request(token, method, path, **kwargs):
        assert method == "GET" and token == "installation-private"
        if path.endswith("actions/runs"):
            assert kwargs["params"]["head_sha"] == HEAD
            payload = {"total_count": 11, "workflow_runs": [
                mocked_run(), mocked_run(head_sha="c" * 40),
                mocked_run(repository={"full_name": "owner/unrelated"}),
            ]}
        elif path.endswith("/attempts/1"):
            payload = mocked_run(run_attempt=1, conclusion="failure")
        elif path.endswith("/artifacts"):
            payload = {"total_count": 1, "artifacts": [
                {"name": "review-agent-ci-evidence", "expired": False, "id": 34, "size_in_bytes": 100}
            ]}
        else:
            payload = mocked_run(id=int(path.split("/")[-1]))
            if path.endswith("/988"):
                payload["head_sha"] = "c" * 40
        calls.append(path)
        return SimpleNamespace(json=lambda: payload)

    async def archive(token, repository, artifact):
        assert token == "installation-private" and repository == "owner/example" and artifact == 34
        return pack("evidence.json", json.dumps({**scenario("changed"), "repository": repository, "pr_number": 8}))

    monkeypatch.setattr("review_agent.github.installation_token", token)
    monkeypatch.setattr("review_agent.github.github_request", request)
    monkeypatch.setattr("review_agent.actions_evidence.fetch_archive", archive)
    assert client.get(prefix + "/actions").status_code == 401
    report = client.get(prefix + "/actions", headers=AUTH).json()
    assert report["truncated"] and len(report["runs"]) == 1
    report = client.get(prefix + "/actions/987", headers=AUTH).json()
    assert [row["conclusion"] for row in report["attempts"]] == ["success", "failure"]
    assert client.get(prefix + "/actions/988/artifact", headers=AUTH).status_code == 409
    report = client.get(prefix + "/actions/987/artifact", headers=AUTH).json()
    assert report["classification"] == "environment_difference"
    assert report["artifact_source"]["artifact_id"] == 34
    assert len([path for path in calls if path.endswith("/artifacts")]) == 1


@pytest.mark.parametrize("filename", ["../evidence.json", "other.json"])
def test_unexpected_archive_files_are_rejected(filename):
    with pytest.raises(ValueError, match="one evidence.json"):
        archive_payload(pack(filename, "{}"))


@pytest.mark.asyncio
async def test_archive_redirect_does_not_forward_token(monkeypatch):
    requests = []
    real_client = httpx.AsyncClient

    def response(request):
        requests.append(request)
        if request.url.host == "api.github.com":
            return httpx.Response(302, headers={"Location": "https://storage.blob.core.windows.net/container/file"})
        return httpx.Response(200, content=b"bytes")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(response), **kwargs,
    ))
    assert await fetch_archive("private-token", "owner/example", 34) == b"bytes"
    assert requests[0].headers["Authorization"] == "Bearer private-token"
    assert "Authorization" not in requests[1].headers


@pytest.mark.asyncio
async def test_unapproved_storage_origin_is_not_contacted(monkeypatch):
    real_client = httpx.AsyncClient

    def response(request):
        assert request.url.host == "api.github.com"
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(response), **kwargs,
    ))
    with pytest.raises(ValueError, match="storage origin"):
        await fetch_archive("private-token", "owner/example", 34)
