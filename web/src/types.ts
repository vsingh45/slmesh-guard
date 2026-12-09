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
