import { useEffect, useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { ErrorNote } from "../components/Bits";
import { useLoad } from "../hooks";

export function DataPrivacy() {
  const { me, signOut } = useAuth();
  const d = useLoad(() => api.dataSettings(), []);
  const [days, setDays] = useState("90");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [confirm, setConfirm] = useState("");
  const [everything, setEverything] = useState(false);
  useEffect(() => { if (d.data) setDays(String(d.data.retention_days)); }, [d.data]);
  const name = me?.workspace.name ?? "";

  const run = async (fn: () => Promise<unknown>, done: string) => {
    setErr(null); setMsg(null);
    try { await fn(); setMsg(done); d.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };

  return (
    <div className="stack">
      <div className="page-head"><h1>Data &amp; privacy</h1><span className="muted small">What is kept, for how long, and who may learn from it</span></div>
      <ErrorNote error={err ?? d.error} />
      {msg && <p className="notice ok" role="status">{msg}</p>}
      <section className="card stack" aria-labelledby="r-h">
        <h2 id="r-h">Retention</h2>
        <p className="muted small">{d.data?.retention_note}</p>
        <div className="row"><label htmlFor="days">Keep events for (days)</label>
          <input id="days" type="text" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} style={{ width: 100 }} />
          <button className="primary" onClick={() => run(() => api.saveDataSettings({ retention_days: Number(days) }), `Events are now kept for ${days} days.`)} disabled={!/^\d+$/.test(days) || Number(days) === d.data?.retention_days}>Save</button></div>
        {d.data && <p className="muted small">Stored now: {Object.entries(d.data.counts).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ")}.</p>}
      </section>
      <section className="card stack" aria-labelledby="t-h">
        <h2 id="t-h">Help improve the guard models</h2>
        <p className="muted small">Off by default. When on, labels that a person in your workspace approved (masked text only, never raw chats) can be used to train SLMesh models. Turning it off stops all future use at once. Data already used in a trained model can’t be pulled back out.</p>
        <label className="row" style={{ gap: ".6rem" }}>
          <input type="checkbox" role="switch" checked={!!d.data?.training_opt_in} disabled={!d.data}
            onChange={(e) => run(() => api.saveDataSettings({ training_opt_in: e.target.checked }), e.target.checked ? "Training use is on." : "Training use is off. Nothing more will be exported.")} />
          <span>Allow approved labels to be used for training</span>
        </label>
      </section>
      <section className="card stack" aria-labelledby="x-h">
        <h2 id="x-h">Delete my data</h2>
        <p className="muted small">Removes all events, held actions, labels, proposals and runs for this workspace. This can’t be undone. The audit log keeps a record that you did it.</p>
        <label className="row" style={{ gap: ".6rem" }}><input type="checkbox" checked={everything} onChange={(e) => setEverything(e.target.checked)} />
          <span>Also delete the workspace itself: policy, API keys, stored provider keys and people</span></label>
        <div><label htmlFor="conf">Type the workspace name (<b>{name}</b>) to confirm</label><input id="conf" type="text" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" /></div>
        <div className="row"><button className="danger" disabled={!name || confirm.trim() !== name}
          onClick={() => run(async () => { const r = await api.deleteData(confirm.trim(), everything); setConfirm(""); if (r.workspace_removed) signOut(); }, everything ? "The workspace was deleted." : "Your data was deleted.")}>Delete data</button></div>
      </section>
    </div>
  );
}
