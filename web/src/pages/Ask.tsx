import { useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorNote } from "../components/Bits";
import { useLoad } from "../hooks";
import type { Answer } from "../types";

export function Ask() {
  const examples = useLoad(() => api.askExamples(), []);
  const [q, setQ] = useState("");
  const [log, setLog] = useState<Answer[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const ask = async (text: string) => {
    if (!text.trim()) return;
    setErr(null); setBusy(true);
    try { const a = await api.ask(text.trim()); setLog((l) => [a, ...l]); setQ(""); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
    finally { setBusy(false); }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void ask(q); };

  return (
    <div className="stack">
      <div className="page-head"><h1>Ask the guard</h1><span className="muted small">Answers come from your own events. Nothing is sent to an AI provider.</span></div>
      <form className="card stack" onSubmit={submit}>
        <label>Your question
          <input type="text" value={q} maxLength={500} onChange={(e) => setQ(e.target.value)} placeholder="How many requests were blocked this week?" />
        </label>
        <div className="row"><button className="primary" type="submit" disabled={busy || !q.trim()}>Ask</button></div>
        <div className="seg" role="group" aria-label="Example questions">
          {(examples.data ?? []).map((e) => <button type="button" key={e} onClick={() => void ask(e)}>{e}</button>)}
        </div>
      </form>
      <ErrorNote error={err} />
      <div className="stack" aria-live="polite">
        {log.map((a, i) => (
          <article key={i} className="card stack" aria-label={`Answer ${log.length - i}`}>
            <b>{a.question}</b>
            <p style={{ whiteSpace: "pre-wrap", margin: 0 }}>{a.answer}</p>
            {a.evidence.length > 0 && <p className="muted small">Based on events: {a.evidence.join(", ")}</p>}
            {a.understood && <p className="muted small">Time range: {a.range}</p>}
          </article>
        ))}
      </div>
    </div>
  );
}
