import { useParams, Link } from "react-router-dom";
import { api } from "../api";
import { RunView } from "../agent";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";

export function Runs() {
  const { runId } = useParams();
  const runs = useLoad(() => api.runs(), [], 5000);
  const sel = runs.data?.find((r) => r.id === runId);
  return (
    <div className="stack">
      <div className="page-head"><h1>Agent runs</h1><span className="muted small">Every run, what it read, what it cost, what it proposed</span></div>
      <ErrorNote error={runs.error} />
      {runs.data && runs.data.length === 0 && <Empty>No runs yet. Use “Ask the agent” on the Today page.</Empty>}
      {sel && <section className="card stack" aria-label="Run detail"><b>{sel.kind === "briefing" ? "Briefing" : sel.goal}</b><p className="muted small" style={{ margin: 0 }}>{when(sel.created_at)} · by {sel.requested_by ?? "unknown"}</p><RunView run={sel} /></section>}
      {runs.data && runs.data.length > 0 && (
        <table style={{ width: "100%", borderCollapse: "collapse" }}><caption className="sr-only">Agent runs</caption>
          <thead><tr><th>When</th><th>Goal</th><th>By</th><th>Status</th><th>Tokens</th><th>Proposals</th></tr></thead>
          <tbody>{runs.data.map((r) => (
            <tr key={r.id}><td>{when(r.created_at)}</td><td><Link to={`/runs/${r.id}`}>{r.kind === "briefing" ? "Briefing" : r.goal.slice(0, 80)}</Link></td><td>{r.requested_by ?? ""}</td>
              <td>{r.status}</td><td>{r.tokens_in + r.tokens_out}</td><td>{r.proposal_ids.length}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}
