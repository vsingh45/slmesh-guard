import { useState } from "react";
import { api } from "../api";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";
import type { ModelJob } from "../types";

const NAME = { text: "Text model", tool_call: "Tool-call model" } as const;
const STATUS: Record<ModelJob["status"], string> = {
  requested: "Waiting for the trainer", training: "Training", ready: "Passed the checks, not released", rejected: "Failed the checks",
  failed: "Stopped with an error", release_requested: "Being released", live: "In use", retired: "Replaced",
  rollback_requested: "Being rolled back", rolled_back: "Rolled back",
};
const BUSY = ["requested", "training", "release_requested", "rollback_requested"];

export function Models() {
  const [err, setErr] = useState<string | null>(null);
  const data = useLoad(() => api.models(), [], 10000);
  const jobs = data.data?.jobs ?? [];
  const labels = data.data?.labels;
  const usable = labels ? labels.text.usable + labels.tool_call.usable : 0;
  const skipped = labels ? labels.text.skipped_cut + labels.tool_call.skipped_cut : 0;
  const busy = jobs.some((j) => BUSY.includes(j.status));
  const act = async (question: string, f: () => Promise<unknown>) => {
    if (!window.confirm(question)) return;
    setErr(null);
    try { await f(); data.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <div className="stack">
      <div className="page-head"><h1>Model</h1>{data.data?.live_version && <span className="muted small">In use: {data.data.live_version}</span>}</div>
      <p className="notice">Nothing trains or changes until you press a button. A new model is kept only if it does better on your marks and no worse on fixed tests, and it is used only after you release it.</p>
      <ErrorNote error={data.error ?? err} />
      {labels && (
        <div className="card stack">
          <p><b>{usable}</b> approved {usable === 1 ? "mark" : "marks"} can be used ({labels.text.usable} text, {labels.tool_call.usable} tool call).
            {skipped > 0 && <span className="muted"> {skipped} left out because their stored text was cut short.</span>}</p>
          {usable > 0 && usable < 10 && <p className="muted small">With very few marks a new model will usually fail the checks.</p>}
          <div className="row"><button className="primary" disabled={!usable || busy} onClick={() => act(`Train on ${usable} approved marks?`, api.trainModel)}>Train</button></div>
        </div>
      )}
      {!data.loading && !data.error && !jobs.length && <div className="card"><Empty>No training yet.</Empty></div>}
      {jobs.map((j) => (
        <article className="card stack" key={j.id} aria-label={`Model ${j.version ?? j.id}`}>
          <div className="row between">
            <span><b>{NAME[j.stage]}</b> <span className={`chip ${j.status === "ready" || j.status === "live" ? "ok" : j.status === "rejected" || j.status === "failed" ? "block" : ""}`}>{STATUS[j.status]}</span></span>
            <span className="muted small">{when(j.requested_at)} · {j.requested_by}</span>
          </div>
          <p className="small">{j.version ? `${j.version} · ` : ""}{j.labels_used} marks used</p>
          {j.result?.before && j.result.after && (
            <p className="small">On marks held back from training: attacks caught {j.result.before.caught} → {j.result.after.caught}, false alarms {j.result.before.false_alarms} → {j.result.after.false_alarms}.</p>
          )}
          {j.result && j.result.failed.length > 0 && <p className="small muted">Failed: {j.result.failed.join("; ")}</p>}
          {j.note && <p className="small muted">{j.note}</p>}
          {j.status === "ready" && <div className="row"><button className="primary" disabled={busy} onClick={() => act(`Release ${j.version}? It replaces the ${NAME[j.stage].toLowerCase()} for every workspace.`, () => api.changeModel(j.id, "release"))}>Release</button></div>}
          {j.status === "live" && <div className="row"><button disabled={busy} onClick={() => act(`Roll back ${j.version}? The model before it is used again.`, () => api.changeModel(j.id, "rollback"))}>Roll back</button></div>}
        </article>
      ))}
    </div>
  );
}
