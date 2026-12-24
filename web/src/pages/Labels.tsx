import { useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { CHECK_LABEL, STAGE_LABEL } from "../components/Chip";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";

const TABS = ["pending", "approved", "rejected"] as const;

export function Labels() {
  const { can } = useAuth();
  const [tab, setTab] = useState<(typeof TABS)[number]>("pending");
  const [err, setErr] = useState<string | null>(null);
  const labels = useLoad(() => api.labels(tab), [tab]);
  const list = labels.data ?? [];
  const review = async (id: string, d: "approve" | "reject") => {
    setErr(null);
    try { await api.reviewLabel(id, d); labels.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <div className="stack">
      <div className="page-head"><h1>Labeling queue</h1></div>
      <p className="notice">A person must approve every label before it can be exported for training, and only workspaces that opted in are exported. Nothing here retrains a model by itself: an admin starts training on the Model page.</p>
      <div className="seg" role="group" aria-label="Status">{TABS.map((t) => <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{t[0].toUpperCase() + t.slice(1)}</button>)}</div>
      <ErrorNote error={labels.error ?? err} />
      {!labels.loading && !list.length && <div className="card"><Empty>No {tab} labels.</Empty></div>}
      {list.map((l) => (
        <article className="card stack" key={l.id} aria-label={`Label ${l.id}`}>
          <div className="row between">
            <span><span className={`chip ${l.label === "safe" ? "ok" : "block"}`}>Should be {l.label}</span> <span className="muted small">{STAGE_LABEL[l.stage]}{l.check_name ? ` · ${CHECK_LABEL[l.check_name] ?? l.check_name}` : ""}</span></span>
            <span className="muted small">{when(l.created_at)}</span>
          </div>
          <pre>{l.text}</pre>
          <p className="muted small">Source: {l.source.replace("_", " ")}{l.reviewed_by ? ` · reviewed by ${l.reviewed_by}` : ""}</p>
          {l.status === "pending" && can("reviewer") && <div className="row"><button className="primary" onClick={() => review(l.id, "approve")}>Approve</button><button onClick={() => review(l.id, "reject")}>Reject</button></div>}
        </article>
      ))}
    </div>
  );
}
