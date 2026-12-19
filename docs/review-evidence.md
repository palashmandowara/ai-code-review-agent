# Review Evidence

Review Agent connects three jobs in one dashboard: review a change, investigate CI evidence, and inspect code it may have left behind. This is a single-operator beta, not a multi-tenant hosted service.

## Run the local demo

From the repository root, with Python 3.11+ and Node available:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
(cd frontend && npm ci && npm run build)
python scripts/e2e_server.py
```

On Windows PowerShell use ` .\.venv\Scripts\Activate.ps1` instead of `source`, and run `npm ci` then `npm run build` in `frontend` before returning to the root. Open **http://127.0.0.1:8765** and enter **browser-test-token**. This is a loopback-only fixture runner with a temporary database, a local rule-based reviewer and a fake GitHub adapter. Do not deploy it.

1. Submit the existing sample diff in **New review**. The real queue and worker produce and persist a rule-based result.
2. Open **demo/checkout #22**. This is a seeded PR, not a real GitHub pull request. Under **CI Evidence**, upload [checkout-ci.json](../examples/evidence/checkout-ci.json). See the specific runner input that differs. Change the PR number in your copy and try again: the review will reject the mismatch.
3. In that same detail page, choose **Cleanup**, then **Inspect pinned Python sources**. Inspect the old caller of `_legacy_fee` and the literal registry that still invokes `_apply_discount`. Preview and download the orphan-only patch. No write is sent to GitHub.
4. Repeat using **Evidence lab** to compare matching inputs, insufficient inputs, and base-pass/head-fail scenarios.

## Real CI inputs

The dashboard does not have automatic GitHub Actions ingestion and does not start reruns. For a completed GitHub review, upload a version 1 JSON bundle for a single test. The API compares repository, PR number and both full commit SHAs with the stored review. It does not certify who created the file. Use unique attempt IDs; duplicate identical IDs are collapsed and conflicting duplicates rejected. A canceled run, skipped test, or missing result is inconclusive, not a failure.

If your CI emits pytest/JUnit XML, put the XML reports and a manifest in one trusted local directory. The manifest uses the same fields as the example bundle, but each attempt replaces `outcome` with `junit` (the local XML basename). Use the exact JUnit `classname::name` and add a short, stable failure signature only when independently known; no raw errors are copied from reports.

```sh
python -m review_agent.ci_capture manifest.json > evidence.json
python -m review_agent.ci_evidence evidence.json
```

Record actual image, runtime, dependency lock identity, workflow identity and test configuration from each attempt. Leave missing signals null; avoid branch labels or floating versions. Never put credentials or full CI logs in a bundle. Uploads and reports aren't retained by this feature; download or keep the original bundle locally if you need it later.

## Decisions and limits

- Same commit does not mean same environment. Compare same-head pass/fail pairs across five recorded inputs. A known difference blocks a flaky verdict in that pair. Missing fields do not match. A matching pair is evidence, not proof; unobserved differences may still exist.
- A revision regression requires two comparable passing base attempts and two comparable head failures with the same explicit signature. Conflicting base outcomes and inconsistent signatures withhold the verdict. A passing rerun does not clear a failed review.
- Cleanup reads both pinned versions of up to five changed Python files via the existing GitHub App read path. The analyzer is lexical and intentionally limited to nested helpers. Retained and withheld items cannot export a patch. Suggestions are bound to the old reviewed SHA; verify your branch and run `git apply --check` before using a patch. No branch creation, auto-apply, or merge.
- The CI classifier and cleanup detector are deterministic. They don't send submitted evidence to the review model or execute repository code. The existing code-review engine has its own separately documented model configuration and permissions.

## Verification

```sh
python -m ruff check review_agent tests scripts/e2e_server.py scripts/evaluate_ci_evidence.py
python -m pytest -q
python scripts/evaluate_ci_evidence.py
cd frontend
npm run build
npx playwright install chromium --only-shell
npm run test:e2e
```

On eight labeled synthetic cases, the naive same-head-pass-and-fail rule flagged three cases as flaky: one positive and two false positives (runner drift and missing dependency identity). The comparison engine flagged one positive, zero false positives and withheld on the missing case. These are designed fixtures, not production accuracy or a comparison against a commercial tool. One integration test generates JUnit artifacts from two actual pytest processes and checks the resulting import. Browser and API tests use a mock GitHub adapter; live installation access and real Action artifact provenance were not verified in this update.

## Read evidence from GitHub Actions

In a completed GitHub PR review, choose **CI Evidence → Load GitHub runs**. This lists up to 10
recent workflow runs on the stored head SHA. A same-commit run with no PR association is labeled
separately. **View attempts** shows up to four attempts with original GitHub links. It does not
infer flakiness from a red and green workflow alone. Runs published only against a synthetic merge
commit are intentionally not matched to the PR head.

Enable **Actions: Read** on the existing GitHub App installation to load runs, attempts, and
artifacts. Approve the permission change in GitHub if required. No write permissions are needed.
The manual import still works independently.

To make test-level evidence available, your trusted workflow can create `evidence.json` using the
collector above and publish it in the same run. Include the actual repository name, PR number,
base SHA, and head SHA; do not hardcode example values. For the relevant job:

```yaml
- name: Publish CI comparison evidence
  uses: actions/upload-artifact@v4
  with:
    name: review-agent-ci-evidence
    path: evidence.json
    if-no-files-found: error
```

Then select **Analyze evidence artifact** on that run. The archive must contain exactly one
`evidence.json` file at the root (max 2 MB uncompressed). The app checks both the run revision and
the bundle's repository, PR number, and base/head against the stored review. The report links to
the original workflow. Fields inside the bundle are supplied by the workflow, not independently
attested. No content is extracted to disk. The installation token is never passed on to storage.
Unknown artifact storage origins are rejected; use manual import if your installation uses an
unsupported storage origin. Nothing is posted, rerun, or retained by this feature.

References: [GitHub Actions workflow runs](https://docs.github.com/en/rest/actions/workflow-runs)
and [artifact API and permissions](https://docs.github.com/en/rest/actions/artifacts).
