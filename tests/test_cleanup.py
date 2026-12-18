import json
import subprocess
import sys
from pathlib import Path

import pytest

from review_agent.cleanup import inspect_file

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "cleanup"
BASE_PATH = EXAMPLE / "base" / "checkout.py"
HEAD_PATH = EXAMPLE / "head" / "checkout.py"
BASE, HEAD = BASE_PATH.read_text(), HEAD_PATH.read_text()


def assess(head=HEAD, base=BASE):
    return inspect_file("checkout.py", base, head)


def test_documented_command_reports_both_decisions_and_exports_only_the_orphan(tmp_path):
    cmd = [
        sys.executable, "-m", "review_agent.cli", "cleanup", "--base", str(BASE_PATH),
        "--head", str(HEAD_PATH), "--path", "checkout.py",
    ]
    result = subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True)
    got = json.loads(result.stdout)
    assert got == json.loads((EXAMPLE / "report.json").read_text())
    assert got["withheld"] == 0
    (candidate,) = got["candidates"]
    assert candidate["symbol"] == "checkout._legacy_fee"
    assert candidate["definition"] == 2
    assert candidate["before"] == [{"line": 9, "text": "estimate = _legacy_fee(price)"}]
    assert candidate["after"] == []
    assert "-    estimate = _legacy_fee(price)" in candidate["change"]
    assert "+    estimate = price + 1" in candidate["change"]
    (retained,) = got["retained"]
    assert retained["symbol"] == "checkout._apply_discount"
    assert retained["definition"] == 5
    assert [(row["kind"], row["line"], row["registry"], row["key"]) for row in retained["after"]] == [
        ("registration", 8, "handlers", "discount"), ("indirect_call", 10, "handlers", "discount"),
    ]
    assert retained["before"] == retained["after"]
    assert "patch" not in retained
    target_path = tmp_path / "checkout.py"
    target_path.write_text(HEAD)
    subprocess.run(["git", "apply", "--check"], cwd=tmp_path, input=candidate["patch"], text=True, check=True)
    subprocess.run(["git", "apply"], cwd=tmp_path, input=candidate["patch"], text=True, check=True)
    patched = target_path.read_text()
    assert patched == HEAD.replace("    def _legacy_fee(amount):\n        return amount + 1\n", "")
    # Execute only the checked-in synthetic fixture here, never repository input in the detector.
    before, after, cleaned = {}, {}, {}
    for source, namespace in [(BASE, before), (HEAD, after), (patched, cleaned)]:
        exec(compile(source, "<public synthetic fixture>", "exec"), namespace)
    assert [ns["checkout"](10) for ns in (before, after, cleaned)] == [9, 9, 9]


def test_not_tied_to_example_names_or_line_numbers():
    def rename(source):
        return source.replace("_legacy_fee", "_round_up").replace(
            "_apply_discount", "_price_item").replace("handlers", "choices")
    got = inspect_file("other.py", rename(BASE), rename(HEAD))
    assert [item["symbol"] for item in got["candidates"]] == ["checkout._round_up"]
    assert [item["symbol"] for item in got["retained"]] == ["checkout._price_item"]


def test_registration_without_a_known_invocation_still_retains_callback():
    got = assess(HEAD.replace('return handlers["discount"](estimate)', "return estimate"))
    retained = got["retained"][0]
    assert [item["kind"] for item in retained["after"]] == ["registration"]
    assert "No execution is inferred" in retained["reason"]
    assert [item["symbol"] for item in got["candidates"]] == ["checkout._legacy_fee"]


@pytest.mark.parametrize(
    "replacement",
    [
        'return handlers[price](estimate)',
        'return handlers["not-registered"](estimate)',
        'return consume(handlers)',
        'return getattr(_apply_discount, "attr")',
        'handlers["discount"] = _legacy_fee\n    return estimate',
        'handlers = estimate\n    return estimate',
        'return _apply_discount',
    ],
)
def test_ambiguous_registry_use_withholds_patches(replacement):
    got = assess(HEAD.replace('return handlers["discount"](estimate)', replacement))
    assert got["candidates"] == []
    assert got["withheld"] == 2
    assert len(got["withheld_details"]) == 2
    assert "retained" not in got


def test_retaining_direct_calls_and_preexisting_unused_helpers():
    got = assess(BASE, BASE)
    assert got["candidates"] == []
    older = BASE.replace("estimate = _legacy_fee(price)", "estimate = price")
    got = assess(HEAD, older)
    assert got["candidates"] == []


def test_modifying_helper_or_empty_parent_is_not_a_candidate():
    assert assess(HEAD.replace("return amount + 1", "return amount + 2"))["withheld"] == 1
    head = "def work(n):\n    def _helper(n):\n        return n\n"
    got = assess(head, head + "    return _helper(n)\n")
    assert got["candidates"] == []
    assert "empty enclosing function" in got["withheld_details"][0]["reason"]


def test_unrecognized_framework_callbacks_and_exports_are_not_candidates():
    head = "def work(n):\n    @route\n    def _helper(n):\n        return n\n    return n\n"
    base = head.removesuffix("    return n\n") + "    return _helper(n)\n"
    assert assess(head, base)["withheld"] == 1
    head = "def exposed(n):\n    return n\n\ndef work(n):\n    return n\n"
    assert assess(head, head.replace("def work(n):\n    return n", "def work(n):\n    return exposed(n)"))[
        "candidates"
    ] == []


def test_generated_and_existing_single_helper_contracts():
    assert inspect_file("generated/example.py", BASE, HEAD) == {"candidates": [], "withheld": 1}
    head = "def work(n):\n    def _helper(n):\n        return n\n    return n\n"
    got = assess(head, head.removesuffix("    return n\n") + "    return _helper(n)\n")
    assert [item["symbol"] for item in got["candidates"]] == ["work._helper"]
