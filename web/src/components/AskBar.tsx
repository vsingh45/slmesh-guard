import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { Answer } from "../types";
import { ErrorNote } from "./Bits";
import { Icon } from "./Icons";

const QUICK = ["What needs my attention?", "What did the guard catch today?", "Which agent triggered the most alerts in the last 7 days?"];

/** Ask a question without leaving Today. Answered from stored events by templates, with no model. */
export function AskBar() {
  const [q, setQ] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ask = async (text: string) => {
    if (!text.trim()) return;
    setErr(null); setBusy(true);
    try { setAnswer(await api.ask(text.trim())); setQ(""); }
    catch (e) { setErr(e instanceof Error ? e.message : "Failed"); }
    finally { setBusy(false); }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void ask(q); };
  return (
    <section className="askbar stack" aria-label="Ask the guard">
      <form onSubmit={submit} className="askbar-form">
        <Icon name="chat" size={20} />
        <input type="text" aria-label="Ask about your traffic" value={q} maxLength={500} onChange={(e) => setQ(e.target.value)} placeholder="Ask your guard: how many requests were blocked this week?" />
        <button className="primary" type="submit" disabled={busy || !q.trim()}>Ask</button>
      </form>
      <div className="seg">{QUICK.map((s) => <button key={s} disabled={busy} onClick={() => void ask(s)}>{s}</button>)}</div>
      <ErrorNote error={err} />
      {answer && (
        <div className="answer pop" role="status">
          <div className="row between"><b>{answer.question}</b><button className="small" onClick={() => setAnswer(null)}>Dismiss</button></div>
          <p style={{ whiteSpace: "pre-wrap", margin: ".35rem 0 0" }}>{answer.answer}</p>
          <Link className="small" to="/ask">More questions</Link>
        </div>
      )}
    </section>
  );
}
