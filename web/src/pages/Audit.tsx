import { useState } from "react";
import { api } from "../api";
import { Empty, ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";

const FILTERS = [["", "Everything"], ["policy", "Policy"], ["hold", "Approvals"], ["key", "Keys"], ["member", "People"], ["auth", "Sign-ins"], ["data", "Data"]] as const;

export function Audit() {
  const [filter, setFilter] = useState("");
  const log = useLoad(() => api.audit(filter || undefined), [filter]);
  const rows = log.data ?? [];
  return (
    <div className="stack">
      <div className="page-head"><h1>Audit log</h1><span className="muted small">Who changed what, kept for 365 days</span></div>
      <div className="seg" role="group" aria-label="Filter">{FILTERS.map(([v, label]) => <button key={v} aria-pressed={filter === v} onClick={() => setFilter(v)}>{label}</button>)}</div>
      <ErrorNote error={log.error} />
      <div className="card">
        {!log.loading && !rows.length ? <Empty>Nothing recorded yet.</Empty> : (
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <caption className="sr-only">Audit log</caption>
            <thead><tr><th scope="col" style={{ textAlign: "left" }}>When</th><th scope="col" style={{ textAlign: "left" }}>Who</th><th scope="col" style={{ textAlign: "left" }}>What</th><th scope="col" style={{ textAlign: "left" }}>Target</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.id} style={{ borderTop: "1px solid var(--line)", verticalAlign: "top" }}>
                <td>{when(r.at)}</td><td>{r.actor}</td><td><code>{r.action}</code></td>
                <td>{r.target}{Object.keys(r.detail).length > 0 && <span className="muted small"> {Object.entries(r.detail).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(", ")}</span>}</td>
              </tr>))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
