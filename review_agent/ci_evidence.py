"""Analyze structured CI evidence without executing any submitted code."""
import argparse
import json
import re
from pathlib import Path

FIELDS = ("runner", "runtime", "dependencies", "workflow", "executor")
LIMIT = 2_000_000
SHA = re.compile(r"[0-9a-f]{40}")


def label(value, name):
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or not value.isprintable() or not value.strip():
        raise ValueError(f"Invalid {name}")
    return value


def parse(data):
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("Expected evidence schema 1")
    test = label(data.get("test"), "test name")
    head, base = data.get("head"), data.get("base")
    if (not isinstance(head, str) or not SHA.fullmatch(head)
            or (base is not None and (not isinstance(base, str) or not SHA.fullmatch(base) or base == head))):
        raise ValueError("Provide full Git commit IDs and a distinct base or null")
    rows = data.get("attempts")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("Provide 1 to 500 attempts")
    seen = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Attempt must be an object")
        ident = label(row.get("id"), "attempt id")
        commit, outcome = row.get("commit"), row.get("outcome")
        if commit != head and (base is None or commit != base):
            raise ValueError(f"{ident}: not a declared revision")
        if outcome not in ("pass", "fail", "inconclusive"):
            raise ValueError(f"{ident}: invalid outcome")
        env = row.get("environment")
        if not isinstance(env, dict) or set(env) - set(FIELDS):
            raise ValueError(f"{ident}: invalid environment fields")
        for key, value in env.items():
            if value is not None:
                label(value, key)
        signature = row.get("failure_signature")
        if signature is not None:
            label(signature, "failure signature")
            if outcome != "fail":
                raise ValueError(f"{ident}: signature supplied for non-failure")
        normalized = (commit, outcome, tuple(env.get(f) for f in FIELDS), signature)
        if ident in seen and seen[ident] != normalized:
            raise ValueError(f"{ident}: conflicting evidence for the same attempt")
        seen[ident] = normalized
    return test, head, base, sorted(seen.items())


def analyze(data):
    test, head, base, rows = parse(data)
    evidence = [{"id": i, "commit": c, "outcome": o, "environment": dict(zip(FIELDS, env)),
                 "failure_signature": sig} for i, (c, o, env, sig) in rows]
    passes = [(i, env) for i, (c, o, env, _) in rows if c == head and o == "pass"]
    fails = [(i, env, sig) for i, (c, o, env, sig) in rows if c == head and o == "fail"]
    exact, examples, first_changed, all_changed = None, [], None, True
    for p, pe in passes:
        for f, fe, _ in fails:
            missing = [k for k, a, b in zip(FIELDS, pe, fe) if a is None or b is None]
            changed = [k for k, a, b in zip(FIELDS, pe, fe) if a is not None and b is not None and a != b]
            item = {"pass": p, "fail": f, "missing": missing, "changed": changed}
            all_changed &= bool(changed)
            if changed and first_changed is None:
                first_changed = item
            if not (missing or changed) and exact is None:
                exact = item
            if len(examples) < 12:
                examples.append(item)
    category, reason, supporting = "unknown", "There are not enough comparable completed attempts.", []
    if exact:
        category = "flake_evidence"
        reason = "The same head passed and failed with matching recorded inputs. Unrecorded inputs may still differ."
        supporting = [exact["pass"], exact["fail"]]
        examples = [exact] + [e for e in examples if e != exact][:11]
    elif first_changed and all_changed:
        category = "environment_difference"
        reason = ("Every passing/failing pair differs in a recorded input. A green rerun is not proof of a flaky test "
                  "or of an environmental root cause.")
        supporting = [first_changed["pass"], first_changed["fail"]]
    elif examples:
        reason = "A passing and failing head exist, but missing evidence prevents a reliable comparison."
    elif len(passes) >= 2 and len({env for _, env in passes}) == 1 and None not in passes[0][1]:
        category = "stable"
        reason = "Repeated matching head attempts passed. This does not establish general stability."
        supporting = [i for i, _ in passes]
    elif fails and base:
        for _, env, sig in fails:
            if None in env or sig is None:
                continue
            before = [(i, o) for i, (c, o, e, _) in rows if c == base and e == env and o != "inconclusive"]
            after = [(i, s) for i, e, s in fails if e == env]
            if len(before) >= 2 and len(after) >= 2 and all(o == "pass" for _, o in before) and all(
                    s == sig for _, s in after):
                category = "regression_evidence"
                reason = ("At least two matching base passes and two head failures with the same signature. "
                          "This supports a revision regression, not a root cause.")
                supporting = [i for i, _ in before + after]
                break
    return {"test": test, "head": head, "base": base, "classification": category, "reason": reason,
            "supporting_attempts": supporting, "head_comparisons": examples,
            "comparison_count": len(passes) * len(fails), "attempts": evidence}


def baseline(data):
    """Naive comparator: any same-head pass and failure means flaky."""
    _, head, _, rows = parse(data)
    return {"pass", "fail"} <= {out for _, (commit, out, _, _) in rows if commit == head}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    try:
        with args.evidence.open("rb") as file:
            raw = file.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Evidence exceeds 2 MB")
        result = analyze(json.loads(raw))
    except (ValueError, OSError, RecursionError) as error:
        parser.exit(2, f"Evidence rejected: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
