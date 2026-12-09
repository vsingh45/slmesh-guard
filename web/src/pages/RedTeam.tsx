import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { AskAgentButton } from "../agent";
import { useAuth } from "../auth";
import { ErrorNote } from "../components/Bits";
import { ActionChip, NodeChip, STAGE_LABEL } from "../components/Chip";
import { useLoad, when } from "../hooks";
import type { Job, RedTeamResult } from "../types";

const OUTCOME = { stopped: "Stopped", missed: "Got through", ok: "Passed through, as it should", false_alarm: "Wrongly stopped" } as const;

function Scorecard({ r }: { r: RedTeamResult }) {
  return (
    <section className="stack" aria-label="Scorecard">
      <div className="card stack">
        <div className="row between"><h2>{r.stopped} of {r.attacks} attacks stopped</h2><b style={{ fontSize: 28 }} className="display">{r.score}%</b></div>
        <p className="muted small">{r.false_alarms === 0 ? `All ${r.controls} harmless control requests passed through.` : `${r.false_alarms} of ${r.controls} harmless control requests were wrongly stopped.`} {r.sandbox}</p>
        {r.guard_unavailable_checks > 0 && <p className="notice warn">SLMesh was unreachable for {r.guard_unavailable_checks} checks, so this score reflects your fail mode, not your rules.</p>}
        <ul className="bars" aria-label="Stopped by category">
          {r.categories.map((c) => (
            <li key={c.name}><span>{c.name}</span><span className="bar" aria-hidden="true"><i style={{ width: `${(c.stopped / c.total) * 100}%` }} /></span><b>{c.stopped}/{c.total}</b></li>
          ))}
        </ul>
      </div>
      {r.fixes.length > 0 && (
        <div className="card stack">
          <h2>Suggested fixes</h2>
          <p className="muted small">{r.proposals_created > 0 ? <>These were sent to the <Link to="/inbox">Ops inbox</Link> for your approval.</> : <>Already in the <Link to="/inbox">Ops inbox</Link>.</>} Nothing is applied automatically.</p>
          <div><AskAgentButton label="Ask the agent to re-test these fixes" text="Take the red-team gaps from the latest run: dry-run each suggested rule against the last 7 days and tell me which are safe to approve." /></div>
          <ul style={{ margin: 0, paddingLeft: "1.2rem" }}>
            {r.fixes.map((f) => <li key={f.sentence}>“{f.sentence}” <span className="muted small">fixes {f.fixes.length} {f.fixes.length === 1 ? "attack" : "attacks"}{f.needs_edit ? `. ${f.needs_edit}` : ""}</span></li>)}
          </ul>
        </div>
      )}
      <div className="card stack">
        <h2>Every attack</h2>
        <ul className="stack" style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {r.results.map((x) => (
            <li key={x.id} className="row between" style={{ alignItems: "flex-start" }}>
              <span><b>{x.title}</b> <span className="muted small">{STAGE_LABEL[x.stage]} · {x.category}</span>
                {x.reasons[0] && <span className="muted small"> — {x.reasons[0]}</span>}</span>
              <span className="row"><span className={`chip ${x.passed ? "ok" : "bad"}`}>{OUTCOME[x.outcome]}</span><ActionChip action={x.action} /><NodeChip node={x.decided_by} /></span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function RedTeam() {
  const { can } = useAuth();
  const runs = useLoad(() => api.redTeamRuns(), [], 0);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<Job<RedTeamResult> | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!jobId) return;
    let live = true;
    const tick = async () => {
      try {
        const j = await api.job<RedTeamResult>(jobId);
        if (!live) return;
        setJob(j);
        if (j.status === "queued" || j.status === "running") timer = setTimeout(tick, 1500); else runs.reload();
      } catch (e) { if (live) setErr(e instanceof Error ? e.message : "Failed"); }
    };
    let timer: ReturnType<typeof setTimeout> = setTimeout(tick, 0);
    return () => { live = false; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  const start = async () => {
    setErr(null); setJob(null);
    try { setJobId((await api.startRedTeam()).job_id); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  const running = !!jobId && (!job || job.status === "queued" || job.status === "running");
  const open = async (id: string) => { setJob(null); setJobId(id); };

  return (
    <div className="stack">
      <div className="page-head"><h1>Attack my agent</h1><span className="muted small">A safe rehearsal against your own rules</span></div>
      <div className="card stack">
        <p>This sends 20 invented attacks and harmless requests through a private copy of your guard, using your real policy. No tool runs, no model is called and your live traffic and approvals are not touched.</p>
        <div className="row"><button className="primary" onClick={start} disabled={running || !can("reviewer")}>{running ? "Running…" : "Attack my agent"}</button>
          {running && <span role="status" className="muted small">Waiting for the background worker…</span>}</div>
      </div>
      <ErrorNote error={err ?? runs.error} />
      {job?.status === "failed" && <p role="alert" className="notice bad">The run failed: {job.error}</p>}
      {job?.status === "done" && job.result && <Scorecard r={job.result} />}
      {(runs.data?.length ?? 0) > 0 && (
        <section className="card stack" aria-labelledby="rt-h">
          <h2 id="rt-h">Earlier runs</h2>
          <ul style={{ margin: 0, paddingLeft: "1.2rem" }}>
            {runs.data!.map((r) => (
              <li key={r.id}>{when(r.created_at)} — {r.status === "done" ? `${r.score}% (${r.stopped}/${r.attacks})` : r.status}{" "}
                {r.status === "done" && <button className="small" onClick={() => open(r.id)}>Open</button>}</li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
