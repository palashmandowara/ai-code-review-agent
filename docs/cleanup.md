# Explainable Python cleanup

Compare a base file and its PR-head version with the same Python AST cleanup
engine extracted from the review agent’s free-beta portal. This command is
offline: it does not load a model, execute the submitted code, fetch a PR,
modify either input, or publish a comment.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
review-agent cleanup --base examples/cleanup/base/checkout.py \
  --head examples/cleanup/head/checkout.py --path checkout.py
python -m pytest -q tests/test_cleanup.py
```

On Windows activate with `.venv\Scripts\Activate.ps1`, and run the
`review-agent cleanup` command on one line. `python -m review_agent.cli cleanup`
is an equivalent entry point.

## What to show

The two [fake checkout revisions](../examples/cleanup/) are synthetic. The
[checked-in output](../examples/cleanup/report.json) comes from running the
command above; the integration test regenerates it and checks it end to end.

| Decision | Evidence in the same change |
| --- | --- |
| Propose deleting `checkout._legacy_fee` | Base line 9 directly called it. Head line 9 replaces that call with `price + 1`. Head line 2 still defines it unmodified but nothing in the verified scope refers to it. |
| Keep `checkout._apply_discount` | Head line 8 binds it to the literal key `discount`; head line 10 still invokes `handlers["discount"]`. Finding no direct call is **not** evidence this callback is unused. No deletion patch is emitted for it. |

The candidate includes a base/head hunk and a separate one-symbol patch against
the head file. The test checks and applies that patch to a temporary copy,
then exercises the original and cleaned versions of the synthetic checkout.
For your own files, export base and head from the exact revisions you want,
provide their repository-relative path, inspect the JSON and verify the patch
against that unchanged head. This CLI neither infers nor certifies the revisions.

## Limits

Only unchanged private nested Python helpers in recognized straight-line local
scopes can receive a patch. The detector recognizes direct calls and local
literal-key callback tables that never escape that scope. Registration alone
is enough to keep the callback; only a recognized dispatch yields an indirect
call site. Rebinding, mutation, escaping aliases, dynamic dispatch keys,
reflection, decorators and other unsupported constructs fail closed. Top-level
exports, generated files, and general framework registries are out of scope.
The detector cannot establish general runtime reachability. These fixtures
verify behavior, not production accuracy.
