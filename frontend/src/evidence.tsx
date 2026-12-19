import { useState } from "react";
import { ActionsEvidence } from "./actions-evidence";

type Attempt = {
  id: string;
  commit: string;
  outcome: string;
  environment: Record<string, string | null>;
  failure_signature: string | null;
};
type Comparison = { pass: string; fail: string; missing: string[]; changed: string[] };
export type Diagnosis = {
  test: string;
  base: string | null;
  head: string;
  classification: string;
  reason: string;
  supporting_attempts: string[];
  attempts: Attempt[];
  head_comparisons: Comparison[];
  comparison_count: number;
  artifact_source?: { workflow_id: number; artifact_id: number; url: string };
};
type Ref = { line: number; text: string; kind?: string };
type Symbol = {
  file: string; symbol: string; definition: number; reason: string;
  before?: Ref[]; after?: Ref[]; change?: string; patch?: string;
};
type Cleanup = {
  candidates: Symbol[]; retained?: Symbol[]; withheld_details?: Symbol[];
  withheld: number; files_analyzed: number; skipped: number; base?: string; head?: string;
};
export type Request = (path: string, options?: RequestInit) => Promise<any>;
const labels: Record<string, string> = {
  stable: "Repeated passes", flake_evidence: "Evidence of flakiness",
  environment_difference: "Environment changed", regression_evidence: "Evidence of a regression",
  unknown: "Not enough evidence",
};
const fields: Record<string, string> = {
  runner: "Runner image", runtime: "Runtime", dependencies: "Dependencies",
  workflow: "Workflow", executor: "Test configuration",
};

function CiReport({ report }: { report: Diagnosis }) {
  const [index, setIndex] = useState(0);
  const compare = report.head_comparisons[index];
  const left = report.attempts.find(a => a.id === compare?.fail);
  const right = report.attempts.find(a => a.id === compare?.pass);
  return <section aria-label="CI diagnosis">
    <div className="evidence-verdict">
      <h3>{labels[report.classification]}</h3>
      <p>{report.reason}</p>
      <code>{report.test}</code>
      {report.artifact_source && <p><a href={report.artifact_source.url} target="_blank" rel="noreferrer">
        GitHub Actions run {report.artifact_source.workflow_id}
      </a> · artifact {report.artifact_source.artifact_id} · Workflow-supplied data</p>}
    </div>
    <p className="revision-line">Base <code>{report.base ?? "Not supplied"}</code><br />Head <code>{report.head}</code></p>
    {left && right && <div className="evidence-comparison">
      {report.head_comparisons.length > 1 && <label className="evidence-label">Comparison
        <select value={index} onChange={event => setIndex(Number(event.target.value))}>
          {report.head_comparisons.map((c, i) =>
            <option key={i} value={i}>{c.fail} vs {c.pass}</option>)}
        </select>
      </label>}
      <div className="evidence-table" tabIndex={0} role="region" aria-label="Run comparison">
      <table><thead><tr><th scope="col">Recorded input</th><th scope="col">Failed: {left.id}</th>
        <th scope="col">Passed: {right.id}</th><th scope="col">Comparison</th></tr></thead>
      <tbody>{Object.entries(fields).map(([field, title]) => {
        const comparison = compare.missing.includes(field) ? "Missing" :
          compare.changed.includes(field) ? "Changed" : "Same";
        return <tr key={field}><th scope="row">{title}</th>
          <td>{left.environment[field] ?? "Not recorded"}</td><td>{right.environment[field] ?? "Not recorded"}</td>
          <td><strong className={comparison === "Same" ? "" : "evidence-highlight"}>{comparison}</strong></td></tr>;
      })}</tbody></table>
      </div>
      {report.comparison_count > report.head_comparisons.length &&
        <p>Showing {report.head_comparisons.length} of {report.comparison_count} comparisons.</p>}
    </div>}
    <details><summary>Recorded attempts ({report.attempts.length})</summary>
      <ul className="attempts">{report.attempts.map(a => <li key={a.id}>
        <strong>{a.id} · {a.outcome}</strong> · {a.commit === report.head ? "head" : "base"}
        {report.supporting_attempts.includes(a.id) && " · supporting evidence"}
        {a.failure_signature && <div>Failure signature: <code>{a.failure_signature}</code></div>}
        <dl>{Object.entries(fields).map(([key, name]) => <div key={key}>
          <dt>{name}</dt><dd>{a.environment[key] ?? "Not recorded"}</dd>
        </div>)}</dl>
      </li>)}</ul>
    </details>
  </section>;
}

function patchDownload(symbol: Symbol) {
  const url = URL.createObjectURL(new Blob([symbol.patch ?? ""], {type: "text/plain;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "review-agent-cleanup.patch";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function CleanupReport({ report }: { report: Cleanup }) {
  const groups = [
    {heading: "Deletion candidates", items: report.candidates, candidate: true},
    {heading: "Retained callbacks", items: report.retained ?? [], candidate: false},
    {heading: "Withheld suggestions", items: report.withheld_details ?? [], candidate: false},
  ];
  return <section aria-label="Cleanup report">
    <p>{report.files_analyzed} Python files analyzed · {report.skipped} skipped · {report.withheld} withheld</p>
    <p>Only nested Python helpers are analyzed. Review every patch against the analyzed revision. Nothing is applied automatically.</p>
    {report.head && <p className="revision-line">Head <code>{report.head}</code></p>}
    {groups.map(({heading, items, candidate}) => <section key={heading}>
      <h3>{heading} ({items.length})</h3>
      {items.map(item => <details key={item.file + ":" + item.symbol}>
        <summary><code>{item.symbol}</code> · {item.file}:{item.definition}</summary>
        <p>{item.reason}</p>
        {([["Base references", item.before], ["Head references", item.after]] as const).map(([label, refs]) =>
          refs && <div key={label}><h4>{label}</h4>{refs.length ? refs.map((ref, i) =>
            <div key={i}>Line {ref.line}{ref.kind ? " · " + ref.kind.replaceAll("_", " ") : ""}: <code>{ref.text}</code></div>) :
            <p>No references found in scope.</p>}</div>)}
        {item.change && <details><summary>Change that removed the reference</summary><pre>{item.change}</pre></details>}
        {candidate && item.patch && <details><summary>Preview proposed patch</summary><pre>{item.patch}</pre>
          <button className="secondary" onClick={() => patchDownload(item)}>Download patch</button>
        </details>}
      </details>)}
    </section>)}
  </section>;
}

export function ReviewEvidence({ request, runId }: { request: Request; runId?: string }) {
  const [view, setView] = useState<"ci" | "cleanup">("ci");
  const [caseName, setCaseName] = useState("changed");
  const [result, setResult] = useState<{ci?: Diagnosis; cleanup?: Cleanup}>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [file, setFile] = useState<File>();
  async function run() {
    setBusy(true);
    setError("");
    try {
      if (!runId) {
        setResult(await request("/evidence/demo?scenario=" + caseName));
      } else if (view === "cleanup") {
        setResult(old => ({...old, cleanup: undefined}));
        const cleanup: Cleanup = await request("/runs/" + runId + "/cleanup");
        setResult(old => ({...old, cleanup}));
      } else {
        setResult(old => ({...old, ci: undefined}));
        if (!file) throw new Error("Choose a JSON evidence file first.");
        if (file.size > 2_000_000) throw new Error("Choose a file under 2 MB.");
        const ci: Diagnosis = await request("/runs/" + runId + "/ci-evidence",
          {method: "POST", body: await file.text()});
        setResult(old => ({...old, ci}));
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel review-evidence" aria-label="Review evidence">
    <div className="panel-head"><div><h2>{runId ? "Review evidence" : "Evidence lab"}</h2>
      <p>{runId ? "Inspect additional evidence for this exact review revision." :
        "Synthetic checkout scenarios · no GitHub connection or live CI data."}</p></div></div>
    <div className="evidence-body">
      <div className="evidence-switch" role="group" aria-label="Evidence view">
        <button aria-pressed={view === "ci"} className="secondary" disabled={busy} onClick={() => {setView("ci"); setError("");}}>CI Evidence</button>
        <button aria-pressed={view === "cleanup"} className="secondary" disabled={busy} onClick={() => {setView("cleanup"); setError("");}}>Cleanup</button>
      </div>
      <div className="evidence-controls">
        {!runId && <>
          <label className="evidence-label">Scenario
            <select value={caseName} disabled={busy} onChange={e => {setCaseName(e.target.value); setResult({}); setError("");}}>
              <option value="changed">Green rerun, different runner</option>
              <option value="match">Mixed outcomes, same recorded inputs</option>
              <option value="missing">Missing dependency evidence</option>
              <option value="regression">Base passes, head fails</option>
            </select>
          </label>
          <button className="primary" disabled={busy} onClick={() => void run()}>Analyze sample</button>
        </>}
        {runId && view === "ci" && <>
          <label className="evidence-label">CI evidence JSON
            <input type="file" accept=".json,application/json" disabled={busy}
              onChange={e => {setFile(e.target.files?.[0]); setResult(old => ({...old, ci: undefined})); setError("");}} />
          </label>
          <button className="primary" disabled={busy || !file} onClick={() => void run()}>Compare runs</button>
          <small>Imported data is not independently verified or saved. No jobs are rerun.</small>
        </>}
        {runId && view === "cleanup" && <button className="primary" disabled={busy} onClick={() => void run()}>
          Inspect pinned Python sources
        </button>}
      </div>
      {runId && view === "ci" && <ActionsEvidence request={request} runId={runId}
        onDiagnosis={ci => {setResult(old => ({...old, ci})); setError("");}} />}
      {busy && <p role="status">Analyzing evidence…</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {!busy && view === "ci" && result.ci && <CiReport key={JSON.stringify(result.ci.head_comparisons)} report={result.ci} />}
      {!busy && view === "cleanup" && result.cleanup && <CleanupReport report={result.cleanup} />}
    </div>
  </section>;
}
