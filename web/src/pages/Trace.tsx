import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { ActionChip, NodeChip, STAGE_LABEL } from "../components/Chip";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";
import type { DemoRun, GuardEvent, TraceStep } from "../types";

const KIND_LABEL: Record<TraceStep["kind"], string> = { user: "User", tool_call: "Agent calls a tool", tool_output: "Tool result", assistant: "Agent answer" };
const STAGE_KIND: Record<string, TraceStep["kind"]> = { input: "user", tool_call: "tool_call", tool_output: "tool_output", output: "assistant" };

export function fromEvents(events: GuardEvent[]): TraceStep[] {
  return events.map((e) => ({
    kind: STAGE_KIND[e.stage], text: e.excerpt, tool: e.tool_name,
    guard: { stage: e.stage, action: e.action, decided_by: e.decided_by, model_version: e.model_version, probability: e.probability, reasons: e.reasons,
             latency_ms: e.latency_ms, explanation: e.explanation, event_id: e.id },
  }));
}
export function fromDemo(d: DemoRun): TraceStep[] {
  return d.steps.map((s) => ({ kind: s.kind, text: s.text, passedText: s.passed_text, tool: s.tool, args: s.args, guard: s.guard }));
}

function Bubble({ s, current }: { s: TraceStep; current: boolean }) {
  const changed = s.passedText != null && s.text != null && s.passedText !== s.text;
  return (
    <div className={`bubble ${s.kind} ${current ? "current" : ""}`} aria-current={current}>
      <span className="who">{KIND_LABEL[s.kind]}{s.tool ? ` · ${s.tool}` : ""}</span>
      {s.kind === "tool_call" && s.args ? <code>{s.tool}({JSON.stringify(s.args)})</code> : <span>{s.text}</span>}
      {changed && <div className="after"><span className="tag">After the guard ({s.guard.action})</span><div>{s.passedText}</div></div>}
    </div>
  );
}

function Check({ s, n, current }: { s: TraceStep; n: number; current: boolean }) {
  const g = s.guard;
  return (
    <div className={`check ${current ? "current" : ""}`} aria-current={current}>
      <div className="row between"><b>{n}. {STAGE_LABEL[g.stage]}</b><ActionChip action={g.action} /></div>
      <div className="row" style={{ margin: ".25rem 0" }}><NodeChip node={g.decided_by} /><span className="muted small">{g.latency_ms ?? 0} ms{g.model_version ? ` · ${g.model_version}` : ""}</span></div>
      {g.reasons.length ? <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{g.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : <span className="muted small">Nothing flagged.</span>}
      {g.explanation && <p className="small" style={{ marginTop: ".3rem" }}>{g.explanation}</p>}
      {g.hold_id && <p className="small" style={{ marginTop: ".3rem" }}>Held as <code>{g.hold_id}</code>. <Link to="/approvals">Review in Approvals</Link></p>}
    </div>
  );
}

function Player({ steps, title, note }: { steps: TraceStep[]; title: string; note?: string }) {
  const [shown, setShown] = useState(1);
  const [playing, setPlaying] = useState(false);
  useEffect(() => { setShown(1); setPlaying(false); }, [steps]);
  useEffect(() => {
    if (!playing) return;
    if (shown >= steps.length) { setPlaying(false); return; }
    const id = setTimeout(() => setShown((n) => n + 1), 1400);
    return () => clearTimeout(id);
  }, [playing, shown, steps.length]);
  const vis = steps.slice(0, shown);
  return (
    <section className="stack" aria-label={`Replay: ${title}`}>
      <div className="card row between">
        <div><h2>{title}</h2>{note && <p className="muted small">{note}</p>}</div>
        <div className="row" role="group" aria-label="Replay controls">
          <button onClick={() => { setPlaying(false); setShown((n) => Math.max(1, n - 1)); }} disabled={shown <= 1}>Back</button>
          <button onClick={() => { setPlaying(false); setShown((n) => Math.min(steps.length, n + 1)); }} disabled={shown >= steps.length}>Next step</button>
          <button className="primary" onClick={() => { if (shown >= steps.length) setShown(1); setPlaying(!playing); }}>{playing ? "Pause" : "Play"}</button>
        </div>
      </div>
      <p className="muted small" role="status">Step {shown} of {steps.length}</p>
      <div className="trace">
        <div className="stack" aria-label="Conversation">
          <h3>Conversation</h3>
          {vis.map((s, i) => <Bubble key={i} s={s} current={i === shown - 1} />)}
        </div>
        <div className="stack" aria-label="Guard checks">
          <h3>Guard checks</h3>
          {vis.map((s, i) => <Check key={i} s={s} n={i + 1} current={i === shown - 1} />)}
        </div>
      </div>
    </section>
  );
}

function Demos({ onRun }: { onRun: (d: DemoRun) => void }) {
  const demos = useLoad(() => api.demos(), []);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async (id: string) => {
    setBusy(id); setErr(null);
    try { onRun(await api.runDemo(id)); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(null); }
  };
  return (
    <section className="card stack" aria-labelledby="demo-h">
      <h2 id="demo-h">Demo mode</h2>
      <p className="muted small">Runs invented traffic through your real guard and policy. The checks appear in the Overview feed with agent “demo:…”.</p>
      <ErrorNote error={err ?? demos.error} />
      <div className="grid cols-2">
        {(demos.data ?? []).map((d) => (
          <button key={d.id} className="scenario" onClick={() => run(d.id)} disabled={!!busy}>
            <b>{d.title}</b><span className="muted">{d.blurb}</span><span className="small" style={{ color: "var(--accent)" }}>{busy === d.id ? "Running…" : "Run this scenario"}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

export function Trace() {
  const { requestId } = useParams();
  const nav = useNavigate();
  const [demo, setDemo] = useState<DemoRun | null>(null);
  const reqs = useLoad(() => api.requests(), [demo]);
  const trace = useLoad(() => (requestId ? api.trace(requestId) : Promise.resolve(null)), [requestId]);
  const steps = demo && (!requestId || requestId === demo.request_id) ? fromDemo(demo) : trace.data ? fromEvents(trace.data.events) : null;

  return (
    <div className="stack">
      <div className="page-head"><h1>Agent trace</h1><span className="muted small">Replay a request, step by step</span></div>
      <div className="grid cols-2">
        <section className="card stack" aria-labelledby="req-h">
          <h2 id="req-h">Recent requests</h2>
          <ErrorNote error={reqs.error} />
          {!reqs.loading && !(reqs.data?.length) && <Empty>No requests yet. Try a demo.</Empty>}
          <ul className="feed-list">
            {(reqs.data ?? []).map((r) => (
              <li key={r.request_id}>
                <button className="feed-item" aria-current={r.request_id === (requestId ?? demo?.request_id)} onClick={() => { setDemo(null); nav(`/trace/${r.request_id}`); }}>
                  <span className="row between"><span><ActionChip action={r.worst_action} /> <b>{r.agent ?? "unnamed agent"}</b></span><span className="muted small">{r.checks} checks</span></span>
                  <span className="muted small">{when(r.started_at)} · {r.request_id}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        <Demos onRun={(d) => { setDemo(d); nav(`/trace/${d.request_id}`); }} />
      </div>
      {steps ? (
        <Player steps={steps} title={demo && !requestId?.length ? demo.title : demo && requestId === demo.request_id ? demo.title : `Request ${requestId}`}
                note={demo && requestId === demo.request_id ? [demo.blurb, ...demo.demo_rules_added.map((r) => `Demo rule added for this run only: ${r}.`)].join(" ")
                  : "Real requests keep only short masked excerpts, not the full conversation."} />
      ) : requestId && trace.error ? <ErrorNote error={trace.error} /> : null}
    </div>
  );
}
