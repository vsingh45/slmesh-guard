export type Action = "allow" | "log" | "redact" | "hold" | "block";
export type Stage = "input" | "tool_output" | "tool_call" | "output";
export type Range = "24h" | "7d" | "30d";

export interface Finding { check: string; label: "risk" | "safe"; probability: number; node: string; explanation?: string | null }
export interface GuardEvent {
  id: string; request_id: string; agent: string | null; stage: Stage; action: Action; top_check: string | null;
  node: string; decided_by: string; probability: number | null; latency_ms: number | null; model_version: string | null;
  excerpt: string | null; reasons: string[]; explanation: string | null; guard_available: boolean; escalated: boolean;
  findings: Finding[]; feedback: string | null; created_at: string; tool_name: string | null;
}
export interface Stats {
  checks: number; by_action: Partial<Record<Action, number>>; by_check: Record<string, number>; by_node: Record<string, number>;
  latency_p95_ms: number; unavailable: number; escalations_today: number; escalation_daily_cap: number;
}
export interface ModelCard {
  backend: "slmesh" | "local-rules"; healthy: boolean; live_version: string | null; node_share: Record<string, number>;
  checks_by_node: Record<string, number>; unavailable: number; escalations_today: number; escalation_daily_cap: number;
}
export interface Hold { id: string; event_id: string; request_id: string; tool_name: string; tool_args_masked: Record<string, unknown>; reasons: string[]; status: string; created_at: string; decided_by: string | null }
export interface Label { id: string; event_id: string; stage: Stage; check_name: string | null; text: string; label: "safe" | "risk"; source: string; status: string; created_at: string; reviewed_by: string | null }
export interface KeyRow { prefix: string; created_at: string; revoked: boolean }
export interface RequestRow { request_id: string; agent: string | null; started_at: string; checks: number; worst_action: Action }

export interface GuardStep {
  stage: Stage; action: Action; decided_by: string; model_version?: string | null; probability?: number | null; reasons: string[];
  latency_ms?: number | null; hold_id?: string | null; explanation?: string | null; event_id?: string | null;
}
export interface TraceStep {
  kind: "user" | "tool_call" | "tool_output" | "assistant";
  text: string | null; passedText?: string | null; tool?: string | null; args?: Record<string, unknown> | null; guard: GuardStep;
}
export interface DemoRun { scenario: string; title: string; blurb: string; request_id: string; worst_action: Action; demo_rules_added: string[]; steps: Array<{ kind: TraceStep["kind"]; text: string | null; passed_text: string | null; tool: string | null; args: Record<string, unknown> | null; guard: GuardStep & { decided_by: string } }> }
export interface DemoInfo { id: string; title: string; blurb: string }
export interface Validation { valid: boolean; error: string | null; line: number | null; warnings: string[] }
export interface Preview { events_replayed: number; skipped: number; changed: number; changes: Record<string, number>; notes: string[]; samples: Array<{ event_id: string; stage: Stage; agent: string | null; excerpt: string | null; was: Action; would_be: Action; reasons: string[] }> }

export interface Proposal {
  id: string; kind: "false_alarm" | "attack_pattern" | "incident" | "redteam_fix" | "agent_rule"; title: string; summary: string;
  body: { suggested_rule?: string | null; markdown?: string; count?: number; needs_edit?: string | null; event_ids?: string[]; request_id?: string };
  status: "pending" | "approved" | "rejected"; edited: boolean; created_at: string; decided_at: string | null; decided_by: string | null;
}
export interface Job<T = unknown> { id: string; kind: string; status: "queued" | "running" | "done" | "failed"; result: T | null; error: string | null; created_at: string; finished_at: string | null }
export interface RedTeamResult {
  attacks: number; stopped: number; controls: number; false_alarms: number; score: number; sandbox: string; proposals_created: number;
  guard_unavailable_checks: number; categories: Array<{ name: string; total: number; stopped: number }>;
  results: Array<{ id: string; category: string; title: string; stage: Stage; expect: "stop" | "pass"; outcome: "stopped" | "missed" | "ok" | "false_alarm"; passed: boolean; action: Action; decided_by: string; reasons: string[] }>;
  fixes: Array<{ sentence: string; summary: string; needs_edit: string | null; fixes: string[] }>;
}
export interface RedTeamRun { id: string; status: Job["status"]; created_at: string; finished_at: string | null; error: string | null; score: number | null; attacks: number | null; stopped: number | null }
export interface Answer { question: string; answer: string; intent: string; evidence: string[]; range: string; understood: boolean; examples?: string[] }

export type Role = "viewer" | "reviewer" | "owner" | "agent";
export interface Me {
  role: Role; actor: string; workspace: { id: string; name: string };
  user: { id: string; email: string; name: string | null } | null; workspaces: Array<{ id: string; name: string; role: Role }>;
}
export interface Member { id: string; email: string; name: string | null; role: "viewer" | "reviewer" | "owner"; created_at: string }
export interface AuditRow { id: string; actor: string; action: string; target: string | null; detail: Record<string, unknown>; at: string }
export interface ProviderKeys { encryption_configured: boolean; keys: Array<{ provider: "openai" | "anthropic"; stored: boolean; last4: string | null; saved_at: string | null }> }
export interface DataSettings { training_opt_in: boolean; retention_days: number; retention_note: string; counts: Record<string, number> }

export interface AgentSettings {
  enabled: boolean; provider: string | null; model: string | null; runs_per_day: number; tokens_per_day: number;
  used_today: { runs: number; tokens: number }; stored_keys: string[]; can_run: boolean; blocked_because: string | null; data_notice: string;
}
export interface AgentStep { n: number; tool: string; args: Record<string, unknown>; result_chars: number; ms: number; note: string | null }
export interface AgentRun {
  id: string; kind: "goal" | "briefing"; goal: string; status: "queued" | "running" | "done" | "failed"; requested_by: string | null;
  provider: string | null; model: string | null; steps: AgentStep[]; answer: string | null; proposal_ids: string[]; error: string | null;
  tokens_in: number; tokens_out: number; created_at: string; finished_at: string | null;
}
export interface Today {
  checks_24h: number; acted_24h: number; acted_per_day_before: number; by_action: Record<string, number>; by_check: Record<string, number>;
  needs_decision: { holds: number; proposals: number; labels: number; proposal_kinds: Record<string, number> };
  notes: Array<{ level: "warn" | "info"; text: string; link: string }>; briefing: AgentRun | null; agent: AgentSettings;
}
