import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { RunView, useAgent } from "../agent";
import { useAuth } from "../auth";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";

const KIND: Record<string, string> = { false_alarm: "false-alarm suggestions", attack_pattern: "attack patterns", incident: "incident write-ups", redteam_fix: "red-team gaps", agent_rule: "agent-proposed rules" };

export function Today() {
  const t = useLoad(() => api.today(), [], 15000);
  const { ask, state, reload } = useAgent();
  const { can } = useAuth();
  const [err, setErr] = useState<string | null>(null);
  const d = t.data;
  const nd = d?.needs_decision;
  const total = nd ? nd.holds + nd.proposals + nd.labels : 0;
  const briefing = async () => { setErr(null); try { await api.startBriefing(); t.reload(); reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } };
  const b = d?.briefing;
  return (
    <div className="stack">
      <div className="page-head"><h1>Today</h1><span className="muted small">What needs a person, what changed, and what to do next</span></div>
      <ErrorNote error={t.error ?? err} />
      <section className="card stack" aria-labelledby="goal-h">
        <h2 id="goal-h">What do you want to get done?</h2>
        <div className="row">
          <button className="primary" onClick={() => ask("")} disabled={!state || !can("reviewer")}>Ask the agent</button>
          <span className="muted small">{!state ? "…" : !can("reviewer") ? "Starting a run needs a reviewer or owner." : state.can_run ? "Try: “stop the repeated injections from support-bot”, “why were emails blocked yesterday?”" : (state.blocked_because ?? "").replace(/^./, (c) => c.toUpperCase())}</span>
        </div>
        <div className="seg" role="group" aria-label="Suggested goals">
          {["What needs my attention?", "Tighten the rules for my busiest agent", "Why were things blocked in the last 24 hours?"].map((g) => <button key={g} disabled={!state || !can("reviewer")} onClick={() => ask(g)}>{g}</button>)}
        </div>
      </section>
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
      <section className="card stack" aria-labelledby="br-h">
        <div className="row between"><h2 id="br-h">Briefing</h2>
          {can("reviewer") && <button className="small" onClick={() => void briefing()} disabled={!d?.agent.can_run} title={d?.agent.blocked_because ?? undefined}>{b ? "Write a new briefing" : "Write a briefing"}</button>}</div>
        {b ? <><p className="muted small" style={{ margin: 0 }}>Written by the agent {when(b.created_at)}. Facts above are computed directly; this is the agent’s reading of them.</p><RunView run={b} /></>
          : <p className="muted small" style={{ margin: 0 }}>{d?.agent.enabled ? "No briefing yet." : "Turn on the dashboard agent in Setup to get a written briefing. Everything above works without it."}</p>}
      </section>
    </div>
  );
}
