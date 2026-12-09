import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { AskAgentButton } from "../agent";
import { useAuth } from "../auth";
import { ActionChip, CHECK_LABEL, NodeChip, STAGE_LABEL } from "../components/Chip";
import { Bars, Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";
import type { Action, GuardEvent, Range, Stats } from "../types";

const RANGES: Range[] = ["24h", "7d", "30d"];
const FILTERS: Array<Action | "all"> = ["all", "block", "hold", "redact", "log", "allow"];

function Totals({ range }: { range: Range }) {
  const s = useLoad<Stats>(() => api.stats(range), [range], 15000);
  const d = s.data;
  return (
    <section className="card" aria-labelledby={`t-${range}`}>
      <h2 id={`t-${range}`}>Last {range === "24h" ? "24 hours" : range === "7d" ? "7 days" : "30 days"}</h2>
      {s.error ? <ErrorNote error={s.error} /> : (
        <dl style={{ margin: ".5rem 0 0" }}>
          {([["Requests checked", d?.checks], ["Blocked", d?.by_action.block ?? 0], ["Redacted", d?.by_action.redact ?? 0], ["Guard p95", d ? `${d.latency_p95_ms} ms` : undefined]] as const).map(([k, v]) => (
            <div className="stat-row" key={k}><dt>{k}</dt><dd style={{ margin: 0 }}><b>{v ?? "…"}</b></dd></div>
          ))}
        </dl>
      )}
    </section>
  );
}

function ModelCardView() {
  const m = useLoad(() => api.model("24h"), [], 15000);
  const d = m.data;
  return (
    <section className="card" aria-labelledby="model-h">
      <div className="row between"><h2 id="model-h">Guard model</h2>{d && <span className={`chip ${d.healthy ? "ok" : "bad"}`}>{d.healthy ? "Healthy" : "Not reachable"}</span>}</div>
      <ErrorNote error={m.error} />
      {d && (
        <div className="stack" style={{ marginTop: ".5rem" }}>
          <dl className="kv">
            <dt>Live version</dt><dd><b>{d.live_version ?? "unknown"}</b> <span className="muted">({d.backend === "slmesh" ? "SLMesh core" : "local rules, demo only"})</span></dd>
            <dt>Big-model budget</dt><dd>{d.escalations_today} of {d.escalation_daily_cap} used today</dd>
            <dt>Checks without a guard</dt><dd>{d.unavailable}</dd>
          </dl>
          <div>
            <h3 style={{ marginBottom: ".4rem" }}>Share of checks by node (24h)</h3>
            <Bars label="Share of checks by node" rows={Object.entries(d.node_share).sort((a, b) => b[1] - a[1]).map(([n, s]) => [`${n} (${d.checks_by_node[n]})`, Math.round(s * 100)])} />
            <p className="muted small" style={{ marginTop: ".4rem" }}>Percent of checks. cheap = fast classifier, slm = small model, big = large-model review, rule = your policy’s tool rules.</p>
          </div>
        </div>
      )}
    </section>
  );
}

function Detail({ ev, onChanged }: { ev: GuardEvent; onChanged: () => void }) {
  const { can } = useAuth();
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const falseAlarm = async () => {
    setErr(null);
    try { await api.feedback(ev.id, "false_alarm"); setMsg("Sent to the labeling queue. A person must approve it before it is used for training."); onChanged(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <aside className="card stack" aria-label="Event detail">
      <div className="row between"><h2>{STAGE_LABEL[ev.stage] ?? ev.stage}</h2><ActionChip action={ev.action} /></div>
      <dl className="kv">
        <dt>Stage</dt><dd>{STAGE_LABEL[ev.stage]}{ev.tool_name ? ` · ${ev.tool_name}` : ""}</dd>
        <dt>Agent</dt><dd>{ev.agent ?? "not named"}</dd>
        <dt>Decided by</dt><dd><NodeChip node={ev.decided_by} /> {ev.escalated && <span className="chip hold">escalated</span>}</dd>
        <dt>Probability</dt><dd>{ev.probability ? `${Math.round(ev.probability * 100)}% risk` : "no risk found"}</dd>
        <dt>Time</dt><dd>{when(ev.created_at)} · {ev.latency_ms ?? 0} ms</dd>
        <dt>Model version</dt><dd>{ev.model_version ?? "unknown"}</dd>
        <dt>What was checked</dt><dd><code>{ev.excerpt}</code></dd>
      </dl>
      <div>
        <h3>Reasons</h3>
        {ev.reasons.length ? <ul style={{ margin: ".25rem 0", paddingLeft: "1.2rem" }}>{ev.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : <p className="muted">Nothing was flagged.</p>}
      </div>
      {ev.explanation && <div><h3>Explanation from SLMesh</h3><p>{ev.explanation}</p></div>}
      {ev.findings.length > 0 && (
        <details><summary>All checks run ({ev.findings.length})</summary>
          <ul style={{ paddingLeft: "1.2rem" }}>{ev.findings.map((f) => <li key={f.check}>{CHECK_LABEL[f.check] ?? f.check}: {f.label} ({Math.round(f.probability * 100)}%, {f.node})</li>)}</ul>
        </details>
      )}
      {msg && <p role="status" className="notice ok">{msg}</p>}
      <ErrorNote error={err} />
      <div className="row">
        <button onClick={falseAlarm} disabled={!!ev.feedback || !!msg || !can("reviewer")}>{ev.feedback ? "Already labeled" : "Mark as false alarm"}</button>
        <Link className="btn" style={{ display: "inline-flex", alignItems: "center" }} to={`/policies?event=${ev.id}`}>Add policy rule</Link>
        <Link to={`/trace/${ev.request_id}`}>See the whole request</Link>
        <AskAgentButton label="Explain with the agent" text={`Explain event ${ev.id}: why did the guard act, was it right, and should a rule change?`} />
      </div>
    </aside>
  );
}

export function Overview() {
  const [range, setRange] = useState<Range>("24h");
  const [filter, setFilter] = useState<Action | "all">("all");
  const [live, setLive] = useState(true);
  const [sel, setSel] = useState<string | null>(null);
  const events = useLoad(() => api.events(filter === "all" ? undefined : filter, 50), [filter], live ? 5000 : 0);
  const stats = useLoad(() => api.stats(range), [range]);
  const list = events.data ?? [];
  const selected = list.find((e) => e.id === sel) ?? null;
  const caught = Object.entries(stats.data?.by_check ?? {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => [CHECK_LABEL[k] ?? k, v] as [string, number]);

  return (
    <div className="stack">
      <div className="page-head"><h1>Overview</h1><span className="muted small">What the guard checked for your agents</span></div>
      <div className="grid cols-3">{RANGES.map((r) => <Totals key={r} range={r} />)}</div>
      <div className="grid cols-2">
        <section className="card" aria-labelledby="caught-h">
          <div className="row between">
            <h2 id="caught-h">What the guard caught</h2>
            <div className="seg" role="group" aria-label="Period">{RANGES.map((r) => <button key={r} aria-pressed={range === r} onClick={() => setRange(r)}>{r}</button>)}</div>
          </div>
          <div style={{ marginTop: ".75rem" }}><Bars label="Checks that fired, by type" rows={caught} /></div>
        </section>
        <ModelCardView />
      </div>
      <div className="grid feed">
        <section className="card" aria-labelledby="feed-h">
          <div className="row between"><h2 id="feed-h">Live feed</h2>
            <button className="small" aria-pressed={live} onClick={() => setLive(!live)}>{live ? "Pause" : "Resume"} live updates</button></div>
          <div className="seg" role="group" aria-label="Filter by action" style={{ margin: ".6rem 0" }}>
            {FILTERS.map((f) => <button key={f} aria-pressed={filter === f} onClick={() => { setFilter(f); setSel(null); }}>{f === "all" ? "All" : f[0].toUpperCase() + f.slice(1)}</button>)}
          </div>
          <ErrorNote error={events.error} />
          {!events.loading && !list.length && <Empty>No checks yet. Run a demo on the Agent trace page, or send a request through the gateway.</Empty>}
          <ul className="feed-list">
            {list.map((e) => (
              <li key={e.id}>
                <button className="feed-item" aria-current={e.id === sel} onClick={() => setSel(e.id)}>
                  <span className="row between"><span><ActionChip action={e.action} /> <b>{STAGE_LABEL[e.stage]}</b>{e.agent ? <span className="muted"> · {e.agent}</span> : null}</span><span className="muted small">{when(e.created_at)}</span></span>
                  <span className="ex">{e.excerpt}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        {selected ? <Detail ev={selected} onChanged={events.reload} key={selected.id} /> : <section className="card"><Empty>Select a check to see why it was decided that way.</Empty></section>}
      </div>
    </div>
  );
}
