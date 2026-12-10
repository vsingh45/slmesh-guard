import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLoad } from "../hooks";
import { ErrorNote } from "./Bits";

/** The oldest waiting items, decidable in place. `version` changes when something new arrives. */
export function Decisions({ version, onDone }: { version: number; onDone: () => void }) {
  const { can } = useAuth();
  const holds = useLoad(() => api.holds("pending"), [version]);
  const props = useLoad(() => api.inbox("pending"), [version]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const decide = async (id: string, fn: () => Promise<unknown>, done: string) => {
    setErr(null); setMsg(null); setBusy(id);
    try { await fn(); setMsg(done); holds.reload(); props.reload(); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
    finally { setBusy(null); }
  };
  if (!can("reviewer")) return null;
  return (
    <div className="stack">
      {(holds.data ?? []).slice(0, 3).map((h) => (
        <article key={h.id} className="decision pop" aria-label={`Decide ${h.tool_name}`}>
          <div><b>{h.tool_name}</b><span className="muted small">{h.reasons?.[0]}</span></div>
          <div className="row">
            <button className="small primary" disabled={busy === h.id} onClick={() => void decide(h.id, () => api.decideHold(h.id, "approve"), "Approved. The retry header is on the Approvals page.")}>Approve</button>
            <button className="small danger" disabled={busy === h.id} onClick={() => void decide(h.id, () => api.decideHold(h.id, "reject"), "Rejected. The call stays removed.")}>Reject</button>
          </div>
        </article>
      ))}
      {(props.data ?? []).slice(0, 3).map((p) => {
        const rule = p.body?.suggested_rule;
        return (
          <article key={p.id} className="decision pop" aria-label={`Decide ${p.title}`}>
            <div><b>{p.title}</b><span className="muted small">{rule ? <>Suggested rule: “{rule}”. <Link to="/inbox">Preview or edit</Link></> : p.summary}</span></div>
            <div className="row">
              <button className="small primary" disabled={busy === p.id || (!!rule && !can("owner"))} onClick={() => void decide(p.id, () => api.decideProposal(p.id, "approve"), rule ? "Rule applied to your policy." : "Acknowledged.")}>{rule ? "Apply rule" : "Acknowledge"}</button>
              <button className="small danger" disabled={busy === p.id} onClick={() => void decide(p.id, () => api.decideProposal(p.id, "reject"), "Dismissed. Nothing changed.")}>Dismiss</button>
            </div>
          </article>
        );
      })}
      {msg && <p className="notice ok" role="status">{msg}</p>}
      <ErrorNote error={err} />
    </div>
  );
}
