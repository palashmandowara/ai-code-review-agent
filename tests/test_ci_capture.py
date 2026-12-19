import json
import subprocess
import sys

import pytest

from review_agent.ci_capture import collect
from review_agent.ci_evidence import analyze
from review_agent.evidence_demo import BASE, ENVIRONMENT, HEAD


def manifest():
    return {"schema": 1, "test": "test_probe::test_price", "base": BASE, "head": HEAD,
            "repository": "owner/example", "pr_number": 8, "attempts": [
                {"id": "first", "commit": HEAD, "junit": "fail.xml",
                 "environment": {**ENVIRONMENT, "runner": "runner-1"}},
                {"id": "second", "commit": HEAD, "junit": "pass.xml",
                 "environment": {**ENVIRONMENT, "runner": "runner-2"}},
            ]}


def test_junit_created_by_two_real_pytest_commands(tmp_path):
    test_file = tmp_path / "test_probe.py"
    test_file.write_text("from pathlib import Path\ndef test_price():\n    assert Path('new-runner').exists()\n")
    for name, status in [("fail", 1), ("pass", 0)]:
        if name == "pass":
            (tmp_path / "new-runner").touch()
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "--junitxml", f"{name}.xml"],
                             cwd=tmp_path, capture_output=True, check=False, timeout=20)
        assert run.returncode == status, run.stdout.decode(errors="replace")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest()))
    run = subprocess.run([sys.executable, "-m", "review_agent.ci_capture", str(tmp_path / "manifest.json")],
                         capture_output=True, check=True, timeout=10)
    bundle = json.loads(run.stdout)
    assert analyze(bundle)["classification"] == "environment_difference"
    assert bundle["attempts"][0]["failure_signature"] is None


def test_junit_rejects_dtd_and_path_traversal(tmp_path):
    data = manifest()
    (tmp_path / "fail.xml").write_text("<!DOCTYPE tests><tests/>")
    with pytest.raises(ValueError, match="DTD"):
        collect(data, tmp_path)
    data["attempts"][0]["junit"] = "../fail.xml"
    with pytest.raises(ValueError, match="basename"):
        collect(data, tmp_path)
