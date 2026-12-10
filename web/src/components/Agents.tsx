import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLoad, when } from "../hooks";
import { Icon, type IconName } from "./Icons";

const POLL_MS = 1500;
const GIVE_UP_AFTER = 40; // about a minute

/** Start a background job and follow it until the worker finishes it. */
function useJob(start: () => Promise<{ job_id: string }>, describe: (result: unknown) => string, onDone: () => void) {
  const [working, setWorking] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => () => clearTimeout(timer.current), []);
  const finish = (text: string) => { setWorking(false); setReport(text); onDone(); };
  const follow = (id: string, tries: number) => {
    timer.current = setTimeout(() => {
      api.job(id).then((j) => {
        if (j.status === "done") finish(describe(j.result));
        else if (j.status === "failed") finish(`Failed: ${j.error ?? "unknown error"}`);
        else if (tries >= GIVE_UP_AFTER) finish("Still queued. Check that the background worker is running.");
        else follow(id, tries + 1);
      }).catch((e: unknown) => finish(e instanceof Error ? e.message : "Failed"));
    }, POLL_MS);
  };
  const run = () => {
    setWorking(true); setReport(null);
    start().then(({ job_id }) => follow(job_id, 0)).catch((e: unknown) => finish(e instanceof Error ? e.message : "Failed"));
  };
  return { working, report, run };
}

function Agent({ icon, name, does, status, working, action, onRun, to, link }: { icon: IconName; name: string; does: string; status: string; working: boolean; action: string; onRun: () => void; to: string; link: string }) {
  const { can } = useAuth();
  return (
    <article className={`agent${working ? " working" : ""}`} aria-label={name}>
      <div className="agent-head"><span className="agent-icon"><Icon name={icon} size={20} /></span><div><b>{name}</b><span className="muted small">{does}</span></div></div>
      <p className="agent-status small" role="status"><i aria-hidden="true" />{working ? "Working…" : status}</p>
      <div className="row between">
        {can("reviewer") ? <button className="small" disabled={working} onClick={onRun}>{action}</button> : <span />}
        <Link className="small" to={to}>{link}</Link>
      </div>
    </article>
  );
}

export function Agents({ onDone }: { onDone: () => void }) {
  const runs = useLoad(() => api.redTeamRuns(), []);
  const ops = useJob(api.scanInbox, (r) => {
    const n = Object.values((r as { proposals_created?: Record<string, number> } | null)?.proposals_created ?? {}).reduce((a, b) => a + b, 0);
    return n ? `Found ${n} new suggestion${n === 1 ? "" : "s"} for you.` : "Scan finished. Nothing new to suggest.";
  }, onDone);
  const red = useJob(api.startRedTeam, (r) => {
    const x = r as { stopped: number; attacks: number } | null;
    return x ? `Stopped ${x.stopped} of ${x.attacks} test attacks.` : "Finished.";
  }, () => { runs.reload(); onDone(); });
  const demo = useLoadDemo(onDone);
  const last = runs.data?.find((r) => r.status === "done");
  return (
    <section aria-labelledby="ag-h" className="stack">
      <h2 id="ag-h">Your agents</h2>
      <div className="grid cols-3">
        <Agent icon="inbox" name="Ops agent" does="Looks for patterns and false alarms, then suggests fixes" status={ops.report ?? "Watching. Scans on a timer."} working={ops.working} action="Scan now" onRun={ops.run} to="/inbox" link="Suggestions" />
        <Agent icon="target" name="Attack agent" does="Attacks a sandbox copy of your policy to find gaps" status={red.report ?? (last ? `Last test stopped ${last.stopped} of ${last.attacks} (${when(last.created_at)}).` : "Not run yet.")} working={red.working} action="Run attack test" onRun={red.run} to="/redteam" link="Scorecard" />
        <Agent icon="trace" name="Demo traffic" does="Sends a poisoned web page through the guard so you can watch it react" status={demo.report ?? "Ready."} working={demo.working} action="Simulate an attack" onRun={demo.run} to="/trace" link="Trace" />
      </div>
    </section>
  );
}

function useLoadDemo(onDone: () => void) {
  const [working, setWorking] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const run = () => {
    setWorking(true); setReport(null);
    api.runDemo("poisoned-web-page")
      .then((r) => setReport(`Guard answered: ${r.worst_action}. See it in the activity below.`))
      .catch((e: unknown) => setReport(e instanceof Error ? e.message : "Failed"))
      .finally(() => { setWorking(false); onDone(); });
  };
  return { working, report, run };
}
