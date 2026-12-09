import { useState } from "react";
import { api } from "../api";
import { AskAgentButton } from "../agent";
import { useAuth } from "../auth";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";
import type { Preview, Proposal } from "../types";

const KIND: Record<Proposal["kind"], string> = {
  false_alarm: "False alarms", attack_pattern: "New attack pattern", incident: "Incident write-up", redteam_fix: "Red-team gap", agent_rule: "Proposed by the agent",
};

function Card({ p, onDone }: { p: Proposal; onDone: () => void }) {
  const { can } = useAuth();
  const original = p.body.suggested_rule ?? "";
  const [rule, setRule] = useState(original);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const hasRule = !!p.body.suggested_rule;
  const dirty = rule.trim() !== original;

  const run = async (fn: () => Promise<void>) => {
    setErr(null); setBusy(true);
    try { await fn(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  };
  const doPreview = () => run(async () => {
    const base = await api.policyYaml();
    const built = await api.build(rule, base.yaml);
    setPreview(await api.preview(built.yaml));
  });
  const approve = () => run(async () => {
    if (dirty) await api.editProposal(p.id, { suggested_rule: rule.trim() });
    const r = await api.decideProposal(p.id, "approve");
    setResult(r.applied ? `Applied to your policy: ${r.applied.summary}` : "Acknowledged. No policy was changed.");
    onDone();
  });
  const reject = () => run(async () => { await api.decideProposal(p.id, "reject"); setResult("Rejected. Nothing was changed."); onDone(); });

  return (
    <article className="card stack" aria-label={`Proposal: ${p.title}`}>
      <div className="row between"><span className="chip node">{KIND[p.kind]}</span><span className="muted small">{when(p.created_at)}</span></div>
      <h3>{p.title}</h3>
      <p>{p.summary}</p>
      {p.kind === "incident" && p.body.markdown && <pre aria-label="Incident write-up" style={{ whiteSpace: "pre-wrap" }}>{p.body.markdown}</pre>}
      {hasRule && (
        <div className="stack">
          <label>Rule to apply if you approve
            <input type="text" value={rule} onChange={(e) => { setRule(e.target.value); setPreview(null); }} />
          </label>
          {p.body.needs_edit && <p className="notice warn">{p.body.needs_edit}</p>}
          <div className="row"><button onClick={doPreview} disabled={busy || !rule.trim()}>Preview last 7 days</button></div>
          {preview && (
            <p className="notice" role="status">
              {preview.changed === 0 ? `No past events would change (${preview.events_replayed} replayed).`
                : `${preview.changed} of ${preview.events_replayed} past events would change: ${Object.entries(preview.changes).map(([k, n]) => `${n}× ${k}`).join(", ")}.`}
              {preview.notes.map((n) => <span key={n} className="muted small"> {n}</span>)}
            </p>
          )}
        </div>
      )}
      <ErrorNote error={err} />
      {result ? <p className="notice ok" role="status">{result}</p> : !can("reviewer") ? <p className="notice">You have view-only access.</p> : (
        <div className="row">
          {hasRule && !can("owner") && <p className="muted small" style={{ margin: 0 }}>Only an owner can apply a rule; you can reject it.</p>}
          <button className="primary" onClick={approve} disabled={busy || (hasRule && !can("owner"))}>{hasRule ? "Approve and apply rule" : "Approve"}</button>
          <button className="danger" onClick={reject} disabled={busy}>Reject</button>
          <AskAgentButton label="Check this with the agent" text={`Review the proposal "${p.title}": is it safe and does it help? Dry-run it if it has a rule.`} />
        </div>
      )}
    </article>
  );
}

export function Inbox() {
  const pending = useLoad(() => api.inbox("pending"), [], 10000);
  const all = useLoad(() => api.inbox("all"), [], 0);
  const [scan, setScan] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const list = pending.data ?? [];
  const decided = (all.data ?? []).filter((p) => p.status !== "pending").slice(0, 8);
  const refresh = () => { pending.reload(); all.reload(); };
  const doScan = async () => {
    setErr(null);
    try { await api.scanInbox(); setScan("Scan queued. The background worker will post anything it finds here within a minute."); setTimeout(refresh, 4000); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <div className="stack">
      <div className="page-head"><h1>Ops inbox</h1><span className="muted small">Suggestions from the ops agent. Nothing changes until you approve it.</span></div>
      <div className="row"><button onClick={doScan}>Scan now</button>{scan && <span className="muted small" role="status">{scan}</span>}</div>
      <ErrorNote error={err ?? pending.error} />
      {!pending.loading && !list.length && <div className="card"><Empty>Nothing to review.</Empty></div>}
      {list.map((p) => <Card key={p.id} p={p} onDone={refresh} />)}
      {decided.length > 0 && (
        <section className="card stack" aria-labelledby="dec-h">
          <h2 id="dec-h">Recently decided</h2>
          <ul style={{ margin: 0, paddingLeft: "1.2rem" }}>{decided.map((p) => <li key={p.id}>{p.title} <span className="muted small">— {p.status}{p.decided_by ? ` by ${p.decided_by}` : ""}{p.edited ? ", edited" : ""}</span></li>)}</ul>
        </section>
      )}
    </div>
  );
}
