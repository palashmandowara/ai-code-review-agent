"""Compare the engine and a same-SHA rerun heuristic on labeled fixtures."""
import json

from review_agent.ci_evidence import analyze, baseline
from review_agent.evidence_demo import scenario

LABELS = {
    "changed": "environment_difference", "match": "flake_evidence", "missing": "unknown",
    "regression": "regression_evidence", "stable": "stable", "timeout": "unknown",
    "mixed-base": "unknown", "different-error": "unknown",
}


def main():
    counts = {name: dict(tp=0, fp=0, tn=0, fn=0) for name in ("baseline", "engine")}
    rows = []
    for name, expected in LABELS.items():
        data = scenario(name)
        actual = analyze(data)["classification"]
        truth = expected == "flake_evidence"
        predictions = {"baseline": baseline(data), "engine": actual == "flake_evidence"}
        for method, verdict in predictions.items():
            key = ("tp" if truth else "fp") if verdict else ("fn" if truth else "tn")
            counts[method][key] += 1
        rows.append(dict(case=name, expected=expected, actual=actual, baseline_flags_flaky=predictions["baseline"]))
    print(json.dumps({
        "dataset": "synthetic designed fixtures", "size": len(rows), "flake_counts": counts,
        "abstained": sum(row["actual"] == "unknown" for row in rows), "cases": rows,
    }, indent=2))
    return int(any(row["expected"] != row["actual"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
