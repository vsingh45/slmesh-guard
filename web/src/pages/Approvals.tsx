import { useState } from "react";
import { api } from "../api";
import { AskAgentButton } from "../agent";
import { useAuth } from "../auth";
import { Empty, ErrorNote } from "../components/Bits";
import { useCopy, useLoad, when } from "../hooks";
import type { Hold } from "../types";

function HeaderBox({ id }: { id: string }) {
  const [copied, copy] = useCopy();
  const line = `X-Guard-Approved-Hold: ${id}`;
  return (
    <div className="notice ok stack" role="status">
      <p><b>Approved.</b> Tell the agent to retry the same tool call with this header. It works once.</p>
      <pre aria-label="Header to send">{line}</pre>
      <button className="small" onClick={() => copy(line, id)}>{copied === id ? "Copied" : "Copy header"}</button>
    </div>
  );
}

function HoldCard({ h, onDone }: { h: Hold; onDone: () => void }) {
  const { can } = useAuth();
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<"approved" | "rejected" | null>(null);
  const decide = async (d: "approve" | "reject") => {
    setErr(null);
    try { await api.decideHold(h.id, d); setDone(d === "approve" ? "approved" : "rejected"); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <article className="card stack" aria-label={`Hold for ${h.tool_name}`}>
      <div className="row between"><h3>{h.tool_name}</h3><span className="muted small">{when(h.created_at)}</span></div>
      <ul style={{ margin: 0, paddingLeft: "1.2rem" }}>{h.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      <pre aria-label="Arguments">{JSON.stringify(h.tool_args_masked, null, 2)}</pre>
      <ErrorNote error={err} />
      {!can("reviewer") ? <p className="notice">You have view-only access. A reviewer or owner has to decide this.</p> : done === "approved" ? <HeaderBox id={h.id} /> : done === "rejected" ? <p className="notice">Rejected. The agent’s call stays removed.</p> : (
        <div className="row"><button className="primary" onClick={() => decide("approve")}>Approve</button><button className="danger" onClick={() => decide("reject")}>Reject</button>
          <AskAgentButton label="Why was this held?" text={`Why was hold ${h.id} (${h.tool_name}) held, and is it risky to approve? Look at the request trace ${h.request_id}.`} /></div>
      )}
    </article>
  );
}

export function Approvals() {
  const pending = useLoad(() => api.holds("pending"), [], 8000);
  const approved = useLoad(() => api.holds("approved"), [], 8000);
  const list = pending.data ?? [];
  const refresh = () => { pending.reload(); approved.reload(); };
  return (
    <div className="stack">
      <div className="page-head"><h1>Approvals</h1><span className="muted small">Actions the guard held for a person</span></div>
      <ErrorNote error={pending.error} />
      {!pending.loading && !list.length && <div className="card"><Empty>Nothing is waiting for you.</Empty></div>}
      {list.map((h) => <HoldCard key={h.id} h={h} onDone={refresh} />)}
      {(approved.data?.length ?? 0) > 0 && (
        <section className="card stack" aria-labelledby="appr-h">
          <h2 id="appr-h">Approved, not used yet</h2>
          <p className="muted small">The agent must send the header below with its retry. Each approval works once.</p>
          {approved.data!.map((h) => <div key={h.id}><b>{h.tool_name}</b> <span className="muted small">approved {h.decided_by ? `by ${h.decided_by}` : ""}</span><HeaderBox id={h.id} /></div>)}
        </section>
      )}
    </div>
  );
}
