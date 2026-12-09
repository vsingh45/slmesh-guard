import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "./api";
import { useAuth } from "./auth";
import { ErrorNote } from "./components/Bits";
import type { AgentRun, AgentSettings } from "./types";

interface AgentCtx { state: AgentSettings | null; ask: (prefill?: string) => void; reload: () => void }
// Without a provider (component tests) there is no agent, so helper buttons stay hidden.
const Ctx = createContext<AgentCtx>({ state: null, ask: () => {}, reload: () => {} });
export const useAgent = () => useContext(Ctx);

export const TOOL_WORDS: Record<string, string> = {
  get_stats: "Counted checks", search_events: "Searched events", get_request_trace: "Read a request trace", get_event: "Read one event",
  get_policy: "Read the policy", list_pending: "Looked at what is waiting", preview_rule: "Dry-ran a rule on the last 7 days", propose_rule: "Left a proposal for approval",
};

export function RunView({ run }: { run: AgentRun }) {
  return (
    <div className="stack" aria-label="Agent run">
      <div className="row"><span className={`chip ${run.status === "done" ? "ok" : run.status === "failed" ? "bad" : "log"}`}>{run.status}</span>
        <span className="muted small">{run.tokens_in + run.tokens_out} tokens{run.model ? ` · ${run.provider} ${run.model}` : ""}</span></div>
      {run.answer && <p style={{ whiteSpace: "pre-wrap", margin: 0 }}>{run.answer}</p>}
      {run.error && <p className="notice warn" role="alert">{run.error}</p>}
      {run.proposal_ids.length > 0 && <p className="notice ok">The agent left {run.proposal_ids.length} proposal{run.proposal_ids.length === 1 ? "" : "s"} for you. Nothing has changed until a person approves in the <Link to="/inbox">Ops inbox</Link>.</p>}
      {run.steps.length > 0 && (
        <details><summary>What it did ({run.steps.length} step{run.steps.length === 1 ? "" : "s"})</summary>
          <ol className="small">{run.steps.map((s) => <li key={s.n}>{TOOL_WORDS[s.tool] ?? s.tool}{Object.keys(s.args).length ? <> <code>{JSON.stringify(s.args)}</code></> : null} <span className="muted">({s.ms} ms)</span></li>)}</ol>
        </details>
      )}
    </div>
  );
}

function GoalPanel({ state, prefill, onClose, onDone }: { state: AgentSettings; prefill: string; onClose: () => void; onDone: () => void }) {
  const { can } = useAuth();
  const [goal, setGoal] = useState(prefill);
  const [run, setRun] = useState<AgentRun | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setInterval>>();
  const busy = !!run && (run.status === "queued" || run.status === "running");
  useEffect(() => () => clearInterval(timer.current), []);
  const poll = (id: string) => {
    clearInterval(timer.current);
    timer.current = setInterval(() => {
      api.run(id).then((r) => { setRun(r); if (r.status === "done" || r.status === "failed") { clearInterval(timer.current); onDone(); } }).catch(() => {});
    }, 1500);
  };
  const go = async () => {
    setErr(null); setRun(null);
    try { const { run_id } = await api.startRun(goal.trim()); setRun(await api.run(run_id)); poll(run_id); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  const blocked = !can("reviewer") ? "Starting an agent run needs a reviewer or owner." : state.blocked_because;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal stack" role="dialog" aria-modal="true" aria-label="Ask the agent" onClick={(e) => e.stopPropagation()}>
        <div className="row between"><h2 style={{ margin: 0 }}>Ask the agent</h2><button className="small" onClick={onClose} aria-label="Close">Close</button></div>
        <p className="muted small">Say what you want in plain words. The agent reads your recent events, can dry-run rules, and can leave proposals. It cannot change anything itself.</p>
        <label>Your goal
          <textarea rows={3} maxLength={600} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Stop the repeated prompt injections from support-bot" />
        </label>
        {blocked && <p className="notice warn">{blocked.charAt(0).toUpperCase() + blocked.slice(1)}{can("owner") && !state.enabled ? <> <Link to="/setup" onClick={onClose}>Open Setup</Link></> : null}</p>}
        <div className="row"><button className="primary" disabled={!!blocked || busy || goal.trim().length < 3} onClick={() => void go()}>{busy ? "Working…" : "Run"}</button>
          <span className="muted small">{state.used_today.runs} of {state.runs_per_day} runs used today</span></div>
        <ErrorNote error={err} />
        <p className="muted small">{state.data_notice}</p>
        {run && <div aria-live="polite"><RunView run={run} /></div>}
      </div>
    </div>
  );
}

export function AgentProvider({ children }: { children: ReactNode }) {
  const { signedIn } = useAuth();
  const [state, setState] = useState<AgentSettings | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const reload = useCallback(() => { api.agentSettings().then(setState).catch(() => setState(null)); }, []);
  useEffect(() => { if (signedIn) reload(); }, [signedIn, reload]);
  return (
    <Ctx.Provider value={{ state, ask: (p = "") => setOpen(p), reload }}>
      {children}
      {open !== null && state && <GoalPanel state={state} prefill={open} onClose={() => setOpen(null)} onDone={reload} />}
    </Ctx.Provider>
  );
}

/** A small "ask the agent about this" button for other pages. Hidden for people who can't start a run. */
export function AskAgentButton({ text, label = "Ask the agent" }: { text: string; label?: string }) {
  const { state, ask } = useAgent();
  const { can } = useAuth();
  if (!state || !can("reviewer")) return null;
  return <button className="small" onClick={() => ask(text)} title={state.can_run ? undefined : state.blocked_because ?? undefined}>{label}</button>;
}
