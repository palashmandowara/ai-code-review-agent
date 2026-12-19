"""Create a CI evidence bundle from JUnit reports; no test execution or network."""
import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from .ci_evidence import FIELDS, LIMIT, parse


def collect(manifest, directory):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("attempts"), list):
        raise ValueError("Expected a manifest with a list of attempts")
    if not 1 <= len(manifest["attempts"]) <= 500:
        raise ValueError("Provide 1 to 500 reports")
    result = {k: v for k, v in manifest.items() if k != "attempts"}
    result["attempts"] = []
    budget = 20_000_000
    for attempt in manifest["attempts"]:
        if not isinstance(attempt, dict):
            raise ValueError("Invalid attempt")
        name = attempt.get("junit")
        if not isinstance(name, str) or "/" in name or "\\" in name or not name.lower().endswith(".xml"):
            raise ValueError("Report must be an XML basename in the manifest directory")
        report = directory / name
        if report.is_symlink():
            raise ValueError("Symbolic-link reports are not supported")
        with report.open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        budget -= len(raw)
        if len(raw) > LIMIT or budget < 0:
            raise ValueError("JUnit inputs exceed the size limit")
        xml = raw.decode("utf-8-sig")
        if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
            raise ValueError("DTD and XML entities are not supported")
        root = ET.fromstring(xml)
        matches = [case for case in root.iter("testcase")
                   if case.get("classname", "") + "::" + case.get("name", "") == result.get("test")]
        if len(matches) > 1:
            raise ValueError("JUnit report contains duplicate cases for this test")
        outcome, signature = "inconclusive", None
        if len(matches) == 1:
            case = matches[0]
            if case.find("error") is None and case.find("skipped") is None:
                failure = case.find("failure")
                outcome = "pass" if failure is None else "fail"
                # Only a deliberately provided stable signature is accepted. Raw failure text can contain secrets.
                signature = attempt.get("failure_signature") if failure is not None else None
        result["attempts"].append({
            "id": attempt.get("id"), "commit": attempt.get("commit"), "outcome": outcome,
            "environment": {k: (attempt.get("environment") or {}).get(k) for k in FIELDS},
            "failure_signature": signature,
        })
    parse(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="JSON manifest; XML reports are relative to its directory")
    args = parser.parse_args()
    try:
        with args.manifest.open("rb") as file:
            raw = file.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Manifest exceeds 2 MB")
        print(json.dumps(collect(json.loads(raw), args.manifest.parent), indent=2))
    except (ValueError, OSError, ET.ParseError, AttributeError, RecursionError) as exc:
        parser.exit(2, f"Capture rejected: {exc}\n")


if __name__ == "__main__":
    main()
