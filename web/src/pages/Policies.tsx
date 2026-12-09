import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { ActionChip } from "../components/Chip";
import { ErrorNote } from "../components/Bits";
import { useLoad } from "../hooks";
import type { Preview, Validation } from "../types";

const EXAMPLES = ["refunds over $200 need approval", "always ask a person before transfer_funds", "never allow delete_files",
  "block emails outside acme.com", "block prompt injection in tool outputs", "block everything when the guard is down"];

export function Policies() {
  const [params] = useSearchParams();
  const saved = useLoad(() => api.policyYaml(), []);
  const [text, setText] = useState("");
  const [base, setBase] = useState("");
  const [val, setVal] = useState<Validation | null>(null);
  const [sentence, setSentence] = useState(params.get("rule") ?? "");
  const [built, setBuilt] = useState<string | null>(null);
  const [prev, setPrev] = useState<{ yaml: string; data: Preview } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ruleErr, setRuleErr] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const loaded = useRef(false);
  const eventId = params.get("event");
  const suggestions = useLoad(() => (eventId ? api.suggest(eventId) : Promise.resolve(null)), [eventId]);

  useEffect(() => { if (saved.data && !loaded.current) { loaded.current = true; setText(saved.data.yaml); setBase(saved.data.yaml); } }, [saved.data]);
  useEffect(() => {
    if (!loaded.current) return;
    const id = setTimeout(() => { api.validate(text).then(setVal).catch((e) => setErr(e.message)); }, 300);
    return () => clearTimeout(id);
  }, [text, saved.data]);

  const dirty = text !== base;
  const previewed = prev?.yaml === text;
  const { can } = useAuth();
  const canSave = can("owner") && !!val?.valid && dirty && previewed && !busy;

  const addRule = async () => {
    setRuleErr(null); setBuilt(null);
    try { const r = await api.build(sentence, text); setText(r.yaml); setBuilt(r.summary); setSentence(""); }
    catch (e) { setRuleErr(e instanceof Error ? e.message : "Failed"); }
  };
  const runPreview = async () => {
    setErr(null); setBusy(true);
    try { setPrev({ yaml: text, data: await api.preview(text) }); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  };
  const save = async () => {
    setErr(null); setBusy(true);
    try { await api.savePolicy(text); setBase(text); setStatus("Saved. New requests use this policy now."); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  };

  const p = prev?.data;
  return (
    <div className="stack">
      <div className="page-head"><h1>Policies</h1><span className="muted small">What the guard does when it finds something</span></div>
      <div className="grid cols-2" style={{ alignItems: "start" }}>
        <div className="stack">
          <section className="card stack" aria-labelledby="rb-h">
            <h2 id="rb-h">Add a rule in plain English</h2>
            {suggestions.data && suggestions.data.sentences.length > 0 && (
              <div><p className="small muted">Suggested from the check you were looking at:</p>
                <div className="seg">{suggestions.data.sentences.map((s) => <button key={s} onClick={() => setSentence(s)}>{s}</button>)}</div></div>
            )}
            <div>
              <label htmlFor="rule">Rule</label>
              <input id="rule" type="text" value={sentence} placeholder="refunds over $200 need approval" onChange={(e) => setSentence(e.target.value)}
                     onKeyDown={(e) => { if (e.key === "Enter" && sentence.trim()) void addRule(); }} />
            </div>
            <div className="seg" aria-label="Examples">{EXAMPLES.map((x) => <button key={x} onClick={() => setSentence(x)}>{x}</button>)}</div>
            <div className="row"><button className="primary" onClick={addRule} disabled={!sentence.trim()}>Add rule to YAML</button></div>
            {ruleErr && <p role="alert" className="notice bad">{ruleErr}</p>}
            {built && <p role="status" className="notice ok">{built} Review it in the editor. Comments in the YAML are not kept when a rule is added.</p>}
          </section>

          <section className="card stack" aria-labelledby="pv-h">
            <h2 id="pv-h">What this would have done to the last 7 days</h2>
            <p className="muted small">Replays your stored checks with the policy in the editor. Required before saving.</p>
            <div className="row"><button onClick={runPreview} disabled={!val?.valid || busy}>{busy ? "Working…" : "Preview impact"}</button>
              {prev && !previewed && <span className="chip hold">Out of date: preview again</span>}</div>
            {p && (
              <div className="stack" aria-live="polite">
                <p><b>{p.changed}</b> of {p.events_replayed} checks would have gone differently.{p.skipped ? <span className="muted small"> ({p.skipped} skipped: demo or no guard.)</span> : null}</p>
                {Object.entries(p.changes).length > 0 && <ul className="diff" style={{ margin: 0, paddingLeft: "1.2rem" }}>{Object.entries(p.changes).map(([k, n]) => <li key={k}>{n} × {k}</li>)}</ul>}
                {p.samples.map((s) => (
                  <div key={s.event_id} className="check"><div className="row"><ActionChip action={s.was} /> → <ActionChip action={s.would_be} /></div>
                    <div className="small muted" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{s.excerpt}</div>{s.reasons[0] && <div className="small">{s.reasons[0]}</div>}</div>
                ))}
                {p.notes.map((n) => <p key={n} className="notice warn small">{n}</p>)}
              </div>
            )}
          </section>
        </div>

        <section className="card stack" aria-labelledby="y-h">
          <h2 id="y-h">Policy YAML</h2>
          <div>
            <label htmlFor="yaml">Edit the policy</label>
            <textarea id="yaml" className="mono yaml" spellCheck={false} value={text} onChange={(e) => { setText(e.target.value); setStatus(null); }}
                      aria-describedby="yaml-status" aria-invalid={val ? !val.valid : undefined} />
          </div>
          <div id="yaml-status" role="status">
            {val?.valid && <p className="notice ok">Valid policy.</p>}
            {val && !val.valid && <p className="notice bad">{val.error}{val.line ? ` (line ${val.line})` : ""}</p>}
            {val?.warnings.map((w) => <p key={w} className="notice warn small">{w}</p>)}
          </div>
          <ErrorNote error={err ?? saved.error} />
          {status && <p role="status" className="notice ok">{status}</p>}
          <div className="row">
            <button className="primary" onClick={save} disabled={!canSave} aria-describedby="save-hint">Save policy</button>
            <button onClick={() => { setText(base); setPrev(null); setBuilt(null); }} disabled={!dirty}>Discard changes</button>
          </div>
          <p id="save-hint" className="muted small">{!dirty ? "No changes." : !val?.valid ? "Fix the errors first." : !previewed ? "Preview the impact first." : "Ready to save."}</p>
        </section>
      </div>
    </div>
  );
}
