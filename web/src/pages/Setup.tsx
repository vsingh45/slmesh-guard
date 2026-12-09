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

function ProviderKeysSection() {
  const pk = useLoad(() => api.providerKeys(), []);
  const [values, setValues] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const save = async (provider: string) => {
    setErr(null); setMsg(null);
    try { await api.setProviderKey(provider, values[provider] ?? ""); setValues((v) => ({ ...v, [provider]: "" })); setMsg(`${provider} key saved, encrypted.`); pk.reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
  };
  const remove = async (provider: string) => { setErr(null); setMsg(null); try { await api.deleteProviderKey(provider); setMsg(`${provider} key removed.`); pk.reload(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } };
  return (
    <section className="card stack" aria-labelledby="pk-h">
      <h2 id="pk-h">Model provider keys</h2>
      <p className="muted small">Stored encrypted. After saving, the key is never shown again (only its last 4 characters) and never appears in logs. Requests that send their own key in <code>X-Upstream-Authorization</code> still use that one.</p>
      {pk.data && !pk.data.encryption_configured && <p className="notice warn">Encryption isn’t set up on this server (no <code>GUARD_MASTER_KEY</code>), so keys can’t be stored. Send your key with each request instead, or ask the operator to set it.</p>}
      <ErrorNote error={err ?? pk.error} />
      {msg && <p className="notice ok" role="status">{msg}</p>}
      {(pk.data?.keys ?? []).map((k) => (
        <div key={k.provider} className="stack">
          <div className="row between"><b style={{ textTransform: "capitalize" }}>{k.provider}</b>
            <span className={`chip ${k.stored ? "ok" : "log"}`}>{k.stored ? `Stored · ends ${k.last4}` : "Not stored"}</span></div>
          <div className="row">
            <input type="password" autoComplete="off" aria-label={`${k.provider} API key`} placeholder={k.stored ? "Paste a new key to replace it" : "Paste your key"} value={values[k.provider] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [k.provider]: e.target.value }))} style={{ flex: 1, minWidth: 200 }} />
            <button className="primary" onClick={() => save(k.provider)} disabled={!(values[k.provider] ?? "").trim() || !pk.data?.encryption_configured}>Save</button>
            {k.stored && <button className="danger" onClick={() => remove(k.provider)} aria-label={`Remove ${k.provider} key`}>Remove</button>}
          </div>
        </div>
      ))}
    </section>
  );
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
      <ProviderKeysSection />
      <section className="card stack" aria-labelledby="s-h">
        <h2 id="s-h">Connect your agent</h2>
        <p className="muted small">Your provider key (OpenAI or Anthropic) can be sent with each request, or stored encrypted above so your agents only need the guard key.{!fresh && " Create a key above and it appears in these snippets."}</p>
        <div className="seg" role="group" aria-label="Language">{(["Python", "TypeScript", "curl"] as const).map((t) => <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{t}</button>)}</div>
        <pre aria-label={`${tab} setup snippet`}>{code}</pre>
        <div className="row"><button className="small" onClick={() => copy(code, "snip")}>{copied === "snip" ? "Copied" : "Copy snippet"}</button></div>
      </section>
    </div>
  );
}
