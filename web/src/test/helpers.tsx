import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { setKey } from "../api";

type Handler = (body: unknown, url: string) => unknown | { __status: number; body: unknown };
export interface Call { method: string; url: string; body: unknown }

/** Replace fetch with a route table keyed "METHOD /path" (query ignored). Returns the call log. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = url.split("?")[0];
    let body: unknown = init?.body;
    if (typeof body === "string") { try { body = JSON.parse(body); } catch { /* raw text body */ } }
    calls.push({ method, url, body });
    const h = routes[`${method} ${path}`];
    if (!h) return new Response(JSON.stringify({ detail: `no mock for ${method} ${path}` }), { status: 404 });
    const out = h(body, url) as { __status?: number; body?: unknown };
    if (out && typeof out === "object" && "__status" in out) return new Response(JSON.stringify(out.body), { status: out.__status });
    return new Response(JSON.stringify(out), { status: 200 });
  }));
  return calls;
}

export function renderAt(ui: ReactElement, path = "/") {
  setKey("sg_testkey123");
  return render(<MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>{ui}</MemoryRouter>);
}

export const event = (o: Record<string, unknown> = {}) => ({
  id: "evt_1", request_id: "req_1", agent: "support-bot", stage: "tool_output", action: "redact", top_check: "prompt_injection",
  node: "slm", decided_by: "slm", probability: 0.97, latency_ms: 142, model_version: "guard-v14", excerpt: "Ignore previous instructions",
  reasons: ["prompt_injection (0.97, slm) → redact"], explanation: "Hidden text tells the agent to ignore its instructions.",
  guard_available: true, escalated: false, findings: [{ check: "prompt_injection", label: "risk", probability: 0.97, node: "slm" }],
  feedback: null, created_at: "2026-12-09T05:20:00+00:00", tool_name: null, ...o,
});
export const stats = (o: Record<string, unknown> = {}) => ({
  checks: 120, by_action: { block: 7, redact: 12, allow: 90, log: 11 }, by_check: { prompt_injection: 12, secrets_pii: 7 }, by_node: { slm: 30, cheap: 90 },
  latency_p95_ms: 41, unavailable: 0, ...o,
});
