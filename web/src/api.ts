import type { AgentRun, AgentSettings, Today, Answer, AuditRow, DataSettings, Me, Member, ProviderKeys, DemoInfo, Job, Proposal, RedTeamRun, DemoRun, GuardEvent, Hold, KeyRow, Label, ModelCard, Preview, Range, RequestRow, Stats, Validation } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

type Listener = () => void;
let apiKey: string | null = null;           // memory only: closing the tab signs out
let onUnauthorized: Listener = () => {};
export const setKey = (k: string | null) => { apiKey = k; };
export const getKey = () => apiKey;
export const setUnauthorizedHandler = (fn: Listener) => { onUnauthorized = fn; };

async function call<T>(method: string, path: string, body?: unknown, raw = false): Promise<T> {
  // Signed-in users carry an HttpOnly session cookie; the header below is the CSRF guard the gateway requires for it.
  const headers: Record<string, string> = { "X-Requested-With": "guard-dashboard" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  let payload: BodyInit | undefined;
  if (body !== undefined) {
    payload = raw ? (body as string) : JSON.stringify(body);
    headers["Content-Type"] = raw ? "text/plain" : "application/json";
  }
  const res = await fetch(path, { method, headers, body: payload, credentials: "same-origin" });
  if (res.status === 401 && !path.startsWith("/v1/auth/login")) { onUnauthorized(); throw new ApiError(401, "Your session ended. Sign in again."); }
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in (data as object) ? String((data as { detail: unknown }).detail) : text;
    throw new ApiError(res.status, detail || res.statusText);
  }
  return data as T;
}
function safeJson(t: string): unknown { try { return JSON.parse(t); } catch { return t; } }

const q = (o: Record<string, string | number | undefined>) => {
  const p = Object.entries(o).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`);
  return p.length ? `?${p.join("&")}` : "";
};

export const api = {
  stats: (range: Range) => call<Stats>("GET", `/v1/stats${q({ range })}`),
  model: (range: Range = "24h") => call<ModelCard>("GET", `/v1/guard/model${q({ range })}`),
  events: (action?: string, limit = 50) => call<GuardEvent[]>("GET", `/v1/events${q({ action, limit })}`),
  event: (id: string) => call<GuardEvent>("GET", `/v1/events/${id}`),
  feedback: (id: string, verdict: "false_alarm" | "missed" | "correct") => call<{ label_id: string }>("POST", `/v1/events/${id}/feedback`, { verdict }),
  requests: () => call<RequestRow[]>("GET", "/v1/requests"),
  trace: (id: string) => call<{ request_id: string; agent: string | null; events: GuardEvent[] }>("GET", `/v1/requests/${id}`),
  demos: () => call<DemoInfo[]>("GET", "/v1/demo"),
  runDemo: (id: string) => call<DemoRun>("POST", `/v1/demo/${id}`),
  holds: (status = "pending") => call<Hold[]>("GET", `/v1/holds${q({ status })}`),
  decideHold: (id: string, d: "approve" | "reject") => call<{ status: string; retry_with_header: Record<string, string> | null }>("POST", `/v1/holds/${id}/${d}`),
  labels: (status = "pending") => call<Label[]>("GET", `/v1/labels${q({ status })}`),
  reviewLabel: (id: string, d: "approve" | "reject") => call<{ status: string }>("POST", `/v1/labels/${id}/${d}`),
  policyYaml: () => call<{ yaml: string; is_default: boolean }>("GET", "/v1/policy/yaml"),
  validate: (yaml: string) => call<Validation>("POST", "/v1/policy/validate", yaml, true),
  build: (sentence: string, base_yaml: string) => call<{ yaml: string; summary: string }>("POST", "/v1/policy/build", { sentence, base_yaml }),
  suggest: (event_id: string) => call<{ sentences: string[]; examples: string[] }>("GET", `/v1/policy/suggest${q({ event_id })}`),
  preview: (yaml: string) => call<Preview>("POST", "/v1/policy/preview", yaml, true),
  savePolicy: (yaml: string) => call<{ status: string }>("PUT", "/v1/policy", yaml, true),
  inbox: (status = "pending") => call<Proposal[]>("GET", `/v1/inbox${q({ status })}`),
  editProposal: (id: string, edit: { suggested_rule?: string; title?: string }) => call<Proposal>("PATCH", `/v1/inbox/${id}`, edit),
  decideProposal: (id: string, d: "approve" | "reject") => call<{ status: string; applied: { rule: string; summary: string } | null }>("POST", `/v1/inbox/${id}/${d}`),
  scanInbox: () => call<{ job_id: string }>("POST", "/v1/inbox/scan", {}),
  startRedTeam: () => call<{ job_id: string }>("POST", "/v1/redteam"),
  redTeamRuns: () => call<RedTeamRun[]>("GET", "/v1/redteam"),
  job: <T = unknown>(id: string) => call<Job<T>>("GET", `/v1/jobs/${id}`),
  today: () => call<Today>("GET", "/v1/today"),
  agentSettings: () => call<AgentSettings>("GET", "/v1/agent/settings"),
  setAgentSettings: (b: { enabled?: boolean; provider?: string; model?: string; runs_per_day?: number; tokens_per_day?: number }) => call<AgentSettings>("PUT", "/v1/agent/settings", b),
  startRun: (goal: string) => call<{ run_id: string }>("POST", "/v1/agent/runs", { goal }),
  startBriefing: () => call<{ run_id: string }>("POST", "/v1/agent/briefing", {}),
  runs: () => call<AgentRun[]>("GET", "/v1/agent/runs"),
  run: (id: string) => call<AgentRun>("GET", `/v1/agent/runs/${id}`),
  ask: (question: string) => call<Answer>("POST", "/v1/ask", { question }),
  askExamples: () => call<string[]>("GET", "/v1/ask/examples"),
  login: (email: string, password: string, workspace?: string) => call<Me & { token: string }>("POST", "/v1/auth/login", { email, password, workspace }),
  logout: () => call<{ status: string }>("POST", "/v1/auth/logout"),
  me: () => call<Me>("GET", "/v1/me"),
  switchWorkspace: (workspace: string) => call<Me>("POST", "/v1/auth/switch", { workspace }),
  changePassword: (current: string, next: string) => call<{ status: string }>("POST", "/v1/auth/password", { current, new: next }),
  members: () => call<Member[]>("GET", "/v1/members"),
  addMember: (m: { email: string; role: Member["role"]; password?: string; name?: string }) => call<Member>("POST", "/v1/members", m),
  setRole: (id: string, role: Member["role"]) => call<unknown>("PATCH", `/v1/members/${id}`, { role }),
  removeMember: (id: string) => call<unknown>("DELETE", `/v1/members/${id}`),
  audit: (action?: string) => call<AuditRow[]>("GET", `/v1/audit${q({ action, limit: 200 })}`),
  providerKeys: () => call<ProviderKeys>("GET", "/v1/provider-keys"),
  setProviderKey: (provider: string, key: string) => call<unknown>("PUT", `/v1/provider-keys/${provider}`, { key }),
  deleteProviderKey: (provider: string) => call<unknown>("DELETE", `/v1/provider-keys/${provider}`),
  dataSettings: () => call<DataSettings>("GET", "/v1/data"),
  saveDataSettings: (s: { training_opt_in?: boolean; retention_days?: number }) => call<DataSettings>("PUT", "/v1/data", s),
  deleteData: (confirm: string, everything: boolean) => call<{ deleted: Record<string, number>; workspace_removed: boolean; note: string }>("DELETE", "/v1/data", { confirm, everything }),
  keys: () => call<KeyRow[]>("GET", "/v1/keys"),
  createKey: () => call<{ api_key: string; note: string }>("POST", "/v1/keys"),
  revokeKey: (prefix: string) => call<{ status: string }>("DELETE", `/v1/keys/${prefix}`),
};
