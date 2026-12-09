import { useState } from "react";
import { api, getKey } from "../api";
import { ErrorNote } from "../components/Bits";
import { useCopy, useLoad, when } from "../hooks";

export function snippets(origin: string, key: string) {
  return {
    Python: `pip install ./sdk/python openai

from slmesh_guard_sdk import openai_client

client = openai_client(
    guard_key="${key}",
    upstream_key="sk-...your OpenAI key...",
    base_url="${origin}",
    agent="support-bot",
)
# the rest of your agent stays the same
client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "Hello"}])`,
    TypeScript: `import OpenAI from "openai";
import { guardOpenAIOptions } from "@slmesh/guard";

const client = new OpenAI(guardOpenAIOptions({
  guardKey: "${key}",
  upstreamKey: process.env.OPENAI_API_KEY,
  baseURL: "${origin}",
  agent: "support-bot",
}));`,
    curl: `curl ${origin}/v1/chat/completions \\
  -H "Authorization: Bearer ${key}" \\
  -H "X-Upstream-Authorization: Bearer $OPENAI_API_KEY" \\
  -H "X-Guard-Agent: support-bot" \\
  -H "Content-Type: application/json" \\
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"Hello"}]}'`,
  };
}

export function Setup() {
  const keys = useLoad(() => api.keys(), []);
  const [fresh, setFresh] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, copy] = useCopy();
  const [tab, setTab] = useState<"Python" | "TypeScript" | "curl">("Python");
  const shownKey = fresh ?? "sg_YOUR_KEY";
  const code = snippets(window.location.origin, shownKey)[tab];
  const own = getKey()?.slice(0, 10);

  const create = async () => { setErr(null); try { setFresh((await api.createKey()).api_key); keys.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } };
  const revoke = async (prefix: string) => { setErr(null); try { await api.revokeKey(prefix); setConfirm(null); keys.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); setConfirm(null); } };

  return (
    <div className="stack">
      <div className="page-head"><h1>Setup</h1><span className="muted small">Connect an agent in one line</span></div>
      <section className="card stack" aria-labelledby="k-h">
        <div className="row between"><h2 id="k-h">API keys</h2><button className="primary" onClick={create}>Create key</button></div>
        <ErrorNote error={err ?? keys.error} />
        {fresh && (
          <div className="notice ok stack" role="status">
            <p><b>New key.</b> Copy it now: only a hash is stored, so it can’t be shown again.</p>
            <pre aria-label="New API key">{fresh}</pre>
            <div className="row"><button className="small" onClick={() => copy(fresh, "key")}>{copied === "key" ? "Copied" : "Copy key"}</button><button className="small" onClick={() => setFresh(null)}>I’ve saved it</button></div>
          </div>
        )}
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <caption className="sr-only">API keys</caption>
          <thead><tr><th scope="col" style={{ textAlign: "left" }}>Key</th><th scope="col" style={{ textAlign: "left" }}>Created</th><th scope="col" style={{ textAlign: "left" }}>Status</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {(keys.data ?? []).map((k) => (
              <tr key={k.prefix} style={{ borderTop: "1px solid var(--line)" }}>
                <td><code>{k.prefix}…</code>{k.prefix === own && <span className="muted small"> (this session)</span>}</td>
                <td>{when(k.created_at)}</td>
                <td><span className={`chip ${k.revoked ? "bad" : "ok"}`}>{k.revoked ? "Revoked" : "Active"}</span></td>
                <td style={{ textAlign: "right" }}>
                  {!k.revoked && k.prefix !== own && (confirm === k.prefix
                    ? <span className="row" style={{ justifyContent: "flex-end" }}><button className="small danger" onClick={() => revoke(k.prefix)}>Yes, revoke {k.prefix}</button><button className="small" onClick={() => setConfirm(null)}>Cancel</button></span>
                    : <button className="small danger" onClick={() => setConfirm(k.prefix)} aria-label={`Revoke key ${k.prefix}`}>Revoke</button>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="card stack" aria-labelledby="s-h">
        <h2 id="s-h">Connect your agent</h2>
        <p className="muted small">Your provider key (OpenAI or Anthropic) stays yours: the guard forwards it and never stores it in v0.2.{!fresh && " Create a key above and it appears in these snippets."}</p>
        <div className="seg" role="group" aria-label="Language">{(["Python", "TypeScript", "curl"] as const).map((t) => <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{t}</button>)}</div>
        <pre aria-label={`${tab} setup snippet`}>{code}</pre>
        <div className="row"><button className="small" onClick={() => copy(code, "snip")}>{copied === "snip" ? "Copied" : "Copy snippet"}</button></div>
      </section>
    </div>
  );
}
