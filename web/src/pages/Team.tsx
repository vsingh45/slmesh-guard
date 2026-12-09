import { useState, type FormEvent } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { ErrorNote } from "../components/Bits";
import { useLoad, when } from "../hooks";
import type { Member } from "../types";

const ROLES: Member["role"][] = ["viewer", "reviewer", "owner"];
const WHAT: Record<Member["role"], string> = {
  viewer: "Can look at everything. Can’t change anything.",
  reviewer: "Can approve or reject held actions and labels, mark false alarms, run red-team and demo runs.",
  owner: "Everything: policy, keys, people, audit log and data controls.",
};

export function Team() {
  const { me } = useAuth();
  const list = useLoad(() => api.members(), []);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Member["role"]>("reviewer");
  const [pw, setPw] = useState("");
  const [confirm, setConfirm] = useState<string | null>(null);

  const run = async (fn: () => Promise<unknown>, done: string) => {
    setErr(null); setMsg(null);
    try { await fn(); setMsg(done); list.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  const add = (e: FormEvent) => { e.preventDefault(); void run(async () => { await api.addMember({ email, role, password: pw || undefined }); setEmail(""); setPw(""); }, `${email} can now sign in as ${role}.`); };

  return (
    <div className="stack">
      <div className="page-head"><h1>Team</h1><span className="muted small">Who can sign in to this workspace</span></div>
      <ErrorNote error={err ?? list.error} />
      {msg && <p className="notice ok" role="status">{msg}</p>}
      <section className="card stack" aria-labelledby="m-h">
        <h2 id="m-h">People</h2>
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <caption className="sr-only">Workspace members</caption>
          <thead><tr><th scope="col" style={{ textAlign: "left" }}>Email</th><th scope="col" style={{ textAlign: "left" }}>Role</th><th scope="col" style={{ textAlign: "left" }}>Added</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {(list.data ?? []).map((m) => (
              <tr key={m.id} style={{ borderTop: "1px solid var(--line)" }}>
                <td>{m.email}{m.id === me?.user?.id && <span className="muted small"> (you)</span>}</td>
                <td><select aria-label={`Role for ${m.email}`} value={m.role} onChange={(e) => void run(() => api.setRole(m.id, e.target.value as Member["role"]), `${m.email} is now ${e.target.value}.`)}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></td>
                <td>{when(m.created_at)}</td>
                <td style={{ textAlign: "right" }}>
                  {confirm === m.id
                    ? <span className="row" style={{ justifyContent: "flex-end" }}><button className="small danger" onClick={() => { setConfirm(null); void run(() => api.removeMember(m.id), `${m.email} was removed.`); }}>Yes, remove {m.email}</button><button className="small" onClick={() => setConfirm(null)}>Cancel</button></span>
                    : <button className="small danger" onClick={() => setConfirm(m.id)} aria-label={`Remove ${m.email}`}>Remove</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <ul className="muted small" style={{ margin: 0, paddingLeft: "1.2rem" }}>{ROLES.map((r) => <li key={r}><b>{r}:</b> {WHAT[r]}</li>)}</ul>
      </section>
      <form className="card stack" onSubmit={add} aria-labelledby="a-h">
        <h2 id="a-h">Add a person</h2>
        <div><label htmlFor="m-email">Email</label><input id="m-email" type="text" inputMode="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></div>
        <div><label htmlFor="m-role">Role</label><select id="m-role" value={role} onChange={(e) => setRole(e.target.value as Member["role"])}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></div>
        <div><label htmlFor="m-pw">First password (10+ characters)</label><input id="m-pw" type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} />
          <p className="muted small">Leave empty if they already have an account in another workspace. Tell them the password in person; they can change it after signing in.</p></div>
        <div className="row"><button className="primary" disabled={!email.trim()}>Add person</button></div>
      </form>
    </div>
  );
}
