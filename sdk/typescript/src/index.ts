/**
 * SLMesh Guard SDK.
 *
 *   import OpenAI from "openai";
 *   import { guardOpenAIOptions } from "@slmesh/guard";
 *   const client = new OpenAI(guardOpenAIOptions({ guardKey: "sg_...", upstreamKey: process.env.OPENAI_API_KEY, agent: "support-bot" }));
 */

const DEFAULT_URL = (globalThis as any).process?.env?.SLMESH_GUARD_URL ?? "http://localhost:8080";

export interface GuardOptions {
  guardKey: string;
  upstreamKey?: string;
  baseURL?: string;
  agent?: string;
}

function headers(o: GuardOptions): Record<string, string> {
  const h: Record<string, string> = {};
  if (o.upstreamKey) h["X-Upstream-Authorization"] = `Bearer ${o.upstreamKey}`;
  if (o.agent) h["X-Guard-Agent"] = o.agent;
  return h;
}

/** Options for `new OpenAI(...)` so every call goes through the guard. */
export function guardOpenAIOptions(o: GuardOptions) {
  return { apiKey: o.guardKey, baseURL: `${(o.baseURL ?? DEFAULT_URL).replace(/\/$/, "")}/v1`, defaultHeaders: headers(o) };
}

/** Options for `new Anthropic(...)` so every call goes through the guard. */
export function guardAnthropicOptions(o: GuardOptions) {
  return { apiKey: o.guardKey, baseURL: (o.baseURL ?? DEFAULT_URL).replace(/\/$/, ""), defaultHeaders: headers(o) };
}

/** Headers for retrying a call a person approved. */
export function approved(...holdIds: string[]): Record<string, string> {
  return { "X-Guard-Approved-Hold": holdIds.join(",") };
}

export type Stage = "input" | "tool_output" | "tool_call" | "output";

export interface CheckResponse {
  request_id: string;
  action: "allow" | "log" | "redact" | "hold" | "block";
  text: string;
  reasons: string[];
  node: string;
  probability: number;
  latency_ms: number;
  event_id: string | null;
  hold_id: string | null;
  guard_available: boolean;
}

/** Direct API for custom agent frameworks and dashboards. */
export class GuardClient {
  private base: string;
  private h: Record<string, string>;

  constructor(o: GuardOptions) {
    this.base = (o.baseURL ?? DEFAULT_URL).replace(/\/$/, "");
    this.h = { Authorization: `Bearer ${o.guardKey}`, "Content-Type": "application/json", ...headers({ ...o, upstreamKey: undefined }) };
  }

  private async req<T>(method: string, path: string, body?: unknown): Promise<T> {
    const r = await fetch(this.base + path, { method, headers: this.h, body: body === undefined ? undefined : JSON.stringify(body) });
    if (!r.ok) throw new Error(`guard ${r.status}: ${await r.text()}`);
    return r.json() as Promise<T>;
  }

  check(stage: Stage, text = "", tool?: { name: string; arguments: Record<string, unknown> }) {
    return this.req<CheckResponse>("POST", "/v1/guard/check", { stage, text, tool: tool ?? null });
  }
  events(action?: string, limit = 50) {
    const q = new URLSearchParams({ limit: String(limit), ...(action ? { action } : {}) });
    return this.req<any[]>("GET", `/v1/events?${q}`);
  }
  stats(range: "24h" | "7d" | "30d" = "24h") { return this.req<any>("GET", `/v1/stats?range=${range}`); }
  holds() { return this.req<any[]>("GET", "/v1/holds"); }
  approveHold(id: string) { return this.req<any>("POST", `/v1/holds/${id}/approve`); }
  rejectHold(id: string) { return this.req<any>("POST", `/v1/holds/${id}/reject`); }
  report(eventId: string, verdict: "false_alarm" | "missed" | "correct") {
    return this.req<any>("POST", `/v1/events/${eventId}/feedback`, { verdict });
  }
}
