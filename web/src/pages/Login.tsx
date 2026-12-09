import { useState, type FormEvent } from "react";
import { useAuth } from "../auth";

export function Login() {
  const { signIn } = useAuth();
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await signIn(key); } catch (err) { setError(err instanceof Error ? err.message : "Could not sign in."); } finally { setBusy(false); }
  };
  return (
    <main className="main" style={{ maxWidth: 440, margin: "10vh auto" }}>
      <form className="card stack" onSubmit={submit}>
        <h1>SLMesh Guard</h1>
        <p className="muted">Sign in with your workspace API key (it starts with <code>sg_</code>). It is kept in this tab only and is gone when you close it.</p>
        <div>
          <label htmlFor="key">Workspace API key</label>
          <input id="key" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} required />
        </div>
        {error && <p role="alert" className="notice bad">{error}</p>}
        <button className="primary" disabled={busy || !key.trim()}>{busy ? "Checking…" : "Sign in"}</button>
      </form>
    </main>
  );
}
