import { Link } from "react-router-dom";
import { api } from "../api";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad } from "../hooks";

const KIND: Record<string, string> = { false_alarm: "false-alarm suggestions", attack_pattern: "attack patterns", incident: "incident write-ups", redteam_fix: "red-team gaps" };

export function Today() {
  const t = useLoad(() => api.today(), [], 15000);
  const d = t.data;
  const nd = d?.needs_decision;
  const total = nd ? nd.holds + nd.proposals + nd.labels : 0;
  return (
    <div className="stack">
      <div className="page-head"><h1>Today</h1><span className="muted small">What needs a person and what changed</span></div>
      <ErrorNote error={t.error} />
      <section className="card stack" aria-labelledby="nd-h">
        <h2 id="nd-h">Waiting for a decision</h2>
        {d && total === 0 && <Empty>Nothing is waiting. The guard is handling everything on its own.</Empty>}
        {nd && nd.holds > 0 && <p style={{ margin: 0 }}><b>{nd.holds}</b> held tool call{nd.holds === 1 ? "" : "s"} <Link to="/approvals">Review in Approvals</Link></p>}
        {nd && nd.proposals > 0 && <p style={{ margin: 0 }}><b>{nd.proposals}</b> proposal{nd.proposals === 1 ? "" : "s"} ({Object.entries(nd.proposal_kinds).map(([k, n]) => `${n} ${KIND[k] ?? k}`).join(", ")}) <Link to="/inbox">Open the Ops inbox</Link></p>}
        {nd && nd.labels > 0 && <p style={{ margin: 0 }}><b>{nd.labels}</b> label{nd.labels === 1 ? "" : "s"} to review <Link to="/labels">Open Labeling</Link></p>}
      </section>
      <section className="card stack" aria-labelledby="ch-h">
        <h2 id="ch-h">Last 24 hours</h2>
        {d && <p style={{ margin: 0 }}><b>{d.checks_24h}</b> checks, <b>{d.acted_24h}</b> where the guard acted (blocked, held, redacted or logged). <Link to="/overview">Charts and live feed</Link></p>}
        {d?.notes.map((n, i) => <p key={i} className={`notice ${n.level === "warn" ? "warn" : ""}`} style={{ margin: 0 }}>{n.text} <Link to={n.link}>Look</Link></p>)}
        {d && d.notes.length === 0 && d.checks_24h > 0 && <p className="muted small" style={{ margin: 0 }}>Nothing unusual compared with the days before.</p>}
      </section>
    </div>
  );
}
