import { useState } from "react";
import type { Diagnosis, Request } from "./evidence";

type Run = {
  id: number; name: string | null; event: string | null; status: string | null;
  conclusion: string | null; attempt: number; linked_pr: boolean; url: string;
};
type Attempt = {
  attempt: number; status: string | null; conclusion: string | null; url: string;
  run_started_at: string | null; updated_at: string | null;
};
type RunList = { head: string; runs: Run[]; truncated: boolean };
type AttemptList = { id: number; name: string | null; attempts: Attempt[]; unavailable: number[]; truncated: boolean };

export function ActionsEvidence({request, runId, onDiagnosis}: {
  request: Request; runId: string; onDiagnosis: (report: Diagnosis) => void;
}) {
  const [history, setHistory] = useState<RunList>();
  const [detail, setDetail] = useState<AttemptList>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const prefix = "/runs/" + runId + "/actions";
  async function load(kind: string, identifier?: number) {
    setBusy(kind);
    setError("");
    try {
      if (kind === "history") {
        setDetail(undefined);
        setHistory(await request(prefix));
      } else if (kind === "attempts") {
        setDetail(undefined);
        setDetail(await request(prefix + "/" + identifier));
      } else {
        const report = await request(prefix + "/" + identifier + "/artifact");
        onDiagnosis(report);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy("");
    }
  }
  return <section aria-label="GitHub Actions history" className="actions-evidence">
    <h3>GitHub Actions</h3>
    <p>Fetch runs for the reviewed commit. A changed run result alone does not prove a flaky test.</p>
    <button className="secondary" disabled={!!busy} onClick={() => void load("history")}>
      {history ? "Refresh GitHub runs" : "Load GitHub runs"}
    </button>
    {busy && <p role="status">Reading from GitHub…</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {history && <>
      <p className="revision-line">Reviewed commit <code>{history.head}</code></p>
      {!history.runs.length && <p>No GitHub Actions runs found for this exact commit.</p>}
      {history.truncated && <p>Showing at most ten recent runs.</p>}
      {history.runs.length > 0 && <ul className="actions-list">{history.runs.map(run => <li key={run.id}>
        <strong>{run.name ?? "Workflow"}</strong> · {run.conclusion ?? run.status ?? "Unknown"}
        <p>{run.event ?? "Unknown trigger"} · {run.linked_pr ? "Linked to this PR" : "Same commit, not linked to this PR"}</p>
        <div className="evidence-switch">
          <a href={run.url} target="_blank" rel="noreferrer">Open run on GitHub</a>
          <button className="secondary" disabled={!!busy} onClick={() => void load("attempts", run.id)}>
            View attempts: {run.name ?? "Workflow"}
          </button>
          <button className="secondary" disabled={!!busy} onClick={() => void load("artifact", run.id)}>
            Analyze evidence artifact: {run.name ?? "Workflow"}
          </button>
        </div>
      </li>)}</ul>}
    </>}
    {detail && <section aria-label="Workflow attempts">
      <h4>{detail.name ?? "Workflow"} attempts</h4>
      {detail.truncated && <p>Showing at most the four latest attempts.</p>}
      {detail.unavailable.length > 0 && <p>Unavailable attempts: {detail.unavailable.join(", ")}.</p>}
      <ul className="attempts">{detail.attempts.map(a => <li key={a.attempt}>
        <a href={a.url} target="_blank" rel="noreferrer">Attempt {a.attempt}</a>
        {" · "}{a.conclusion ?? a.status ?? "Unknown"}
        {a.run_started_at && " · " + new Date(a.run_started_at).toLocaleString()}
      </li>)}</ul>
      <p>These are workflow-level results. The evidence artifact has the test-level inputs if the workflow published it.</p>
    </section>}
  </section>;
}
