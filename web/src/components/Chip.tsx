import type { Action } from "../types";

export function ActionChip({ action }: { action: Action }) {
  return <span className={`chip ${action}`}>{action}</span>;
}
export function NodeChip({ node }: { node: string }) {
  const label = { cheap: "cheap node", slm: "small model", big: "big model", rule: "policy rule", none: "not checked" }[node] ?? node;
  return <span className="chip node" title={`decided by: ${node}`}>{label}</span>;
}
export const STAGE_LABEL: Record<string, string> = { input: "User message", tool_output: "Tool output", tool_call: "Tool call", output: "Answer" };
export const CHECK_LABEL: Record<string, string> = {
  prompt_injection: "Prompt injection", secrets_pii: "Secrets and personal data", dangerous_tool_call: "Dangerous tool call", exfiltration: "Data leaving the company",
};
