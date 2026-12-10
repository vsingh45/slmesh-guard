import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Agents } from "../components/Agents";
import { AskBar } from "../components/AskBar";
import { Decisions } from "../components/Decisions";
import { Bars, Empty, ErrorNote } from "../components/Bits";
import { ActionChip, CHECK_LABEL, STAGE_LABEL } from "../components/Chip";
import { useLoad, when } from "../hooks";

const KIND: Record<string, string> = { false_alarm: "false-alarm suggestions", attack_pattern: "attack patterns", incident: "incident write-ups", redteam_fix: "red-team gaps" };

export function Today() {
  const [live, setLive] = useState(true);
  const t = useLoad(() => api.today(), [], live ? 4000 : 0);
  const events = useLoad(() => api.events(undefined, 50), [], live ? 4000 : 0);
  const refresh = () => { t.reload(); events.reload(); };
  const d = t.data;
  const nd = d?.needs_decision;
  const total = nd ? nd.holds + nd.proposals + nd.labels : 0;
  const acted = (events.data ?? []).filter((e) => e.action !== "allow").slice(0, 6);
  const caught = Object.entries(d?.by_check ?? {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => [CHECK_LABEL[k] ?? k, v] as [string, number]);
  const tiles: Array<[string, number | undefined, boolean?]> = [
    ["Checks in 24 hours", d?.checks_24h], ["Times the guard stepped in", d?.acted_24h],
    ["Requests blocked", d ? d.by_action.block ?? 0 : undefined], ["Waiting for you", d ? total : undefined, total > 0],
  ];
  return (
    <div className="stack">
      <div className="page-head">
        <h1>Today</h1>
        <button className={`small live${live ? " on" : ""}`} aria-pressed={live} onClick={() => setLive(!live)}><i aria-hidden="true" />{live ? "Live" : "Paused"}</button>
      </div>
      <AskBar />
      <ErrorNote error={t.error} />
      {d?.notes.map((n, i) => <p key={i} className={`notice ${n.level === "warn" ? "warn" : ""}`}>{n.text} <Link to={n.link}>Look</Link></p>)}
      <div className="tiles">
        {tiles.map(([label, value, attention]) => <div key={label} className={`tile${attention ? " attention" : ""}`}><b key={value} className="pop">{value ?? "…"}</b><span>{label}</span></div>)}
      </div>
      <div className="grid cols-2">
        <section className="card stack" aria-labelledby="nd-h">
          <h2 id="nd-h">Waiting for a decision</h2>
          {d && total === 0 && <Empty>Nothing is waiting. The guard is handling everything on its own.</Empty>}
          {nd && total > 0 && (
            <ul className="todo">
              {nd.holds > 0 && <li><span><b>{nd.holds}</b> held tool call{nd.holds === 1 ? "" : "s"}</span> <Link to="/approvals">Review in Approvals</Link></li>}
              {nd.proposals > 0 && <li><span><b>{nd.proposals}</b> proposal{nd.proposals === 1 ? "" : "s"} ({Object.entries(nd.proposal_kinds).map(([k, n]) => `${n} ${KIND[k] ?? k}`).join(", ")})</span> <Link to="/inbox">Open the Ops inbox</Link></li>}
              {nd.labels > 0 && <li><span><b>{nd.labels}</b> label{nd.labels === 1 ? "" : "s"} to review</span> <Link to="/labels">Open Labeling</Link></li>}
            </ul>
          )}
          <Decisions version={total} onDone={refresh} />
        </section>
        <section className="card stack" aria-labelledby="ch-h">
          <h2 id="ch-h">Threats caught (24 hours)</h2>
          <Bars label="Threats caught, by type" rows={caught} />
        </section>
      </div>
      <Agents onDone={refresh} />
      <section className="card stack" aria-labelledby="ra-h">
        <div className="row between"><h2 id="ra-h">Recent activity</h2><Link to="/overview">Charts and live feed</Link></div>
        {!events.loading && !acted.length && <Empty>The guard hasn’t had to step in recently.</Empty>}
        <ul className="activity">
          {acted.map((e) => (
            <li key={e.id} className="slide">
              <Link to={`/trace/${e.request_id}`}>
                <ActionChip action={e.action} />
                <b>{STAGE_LABEL[e.stage] ?? e.stage}</b>
                <span className="ex">{e.excerpt}</span>
                <span className="muted small">{when(e.created_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
