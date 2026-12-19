"""Synthetic scenarios with disclosed labels; never presented as live incidents."""
from importlib.resources import files

from .ci_evidence import analyze
from .cleanup import inspect_file

BASE = "a" * 40
HEAD = "b" * 40
ENVIRONMENT = {
    "runner": "ubuntu-image-22.04.8", "runtime": "Python 3.11.9",
    "dependencies": "pricing-lock-v1", "workflow": "checkout-tests-v1", "executor": "pytest-default",
}


def scenario(name):
    baseline, current = dict(ENVIRONMENT), dict(ENVIRONMENT)
    modes = {"changed", "match", "missing", "regression", "stable", "mixed-base", "timeout", "different-error"}
    if name not in modes:
        raise ValueError("Unknown example")
    if name == "changed":
        baseline["runner"] = "ubuntu-image-22.04.9"
    if name == "missing":
        del baseline["dependencies"]

    def row(ident, commit, outcome, environment, signature="fee-mismatch"):
        return {"id": ident, "commit": commit, "outcome": outcome, "environment": environment,
                "failure_signature": signature if outcome == "fail" else None}

    attempts = [row("attempt-1", HEAD, "fail", current), row("attempt-2", HEAD, "pass", baseline)]
    if name in {"regression", "mixed-base", "different-error"}:
        attempts = [
            row("base-1", BASE, "pass", current),
            row("base-2", BASE, "fail" if name == "mixed-base" else "pass", current),
            row("head-1", HEAD, "fail", current),
            row("head-2", HEAD, "fail", current, "other-failure" if name == "different-error" else "fee-mismatch"),
        ]
    if name == "stable":
        attempts[0] = row("attempt-1", HEAD, "pass", current)
    if name == "timeout":
        attempts[0] = row("attempt-1", HEAD, "inconclusive", current)
    return {"schema": 1, "test": "checkout::test_fee", "base": BASE, "head": HEAD, "attempts": attempts}


def demo(name):
    fixtures = files("review_agent").joinpath("fixtures")
    cleanup = inspect_file("checkout.py", fixtures.joinpath("checkout.base.txt").read_text("utf-8"),
                           fixtures.joinpath("checkout.head.txt").read_text("utf-8"))
    return {"ci": analyze(scenario(name)), "cleanup": {**cleanup, "files_analyzed": 1, "skipped": 0}}
