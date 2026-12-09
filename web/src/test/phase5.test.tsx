import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AgentProvider } from "../agent";
import { AuthProvider } from "../auth";
import { Approvals } from "../pages/Approvals";
import { Runs } from "../pages/Runs";
import { Setup } from "../pages/Setup";
import { Today } from "../pages/Today";
import { mockApi } from "./helpers";

const me = (role: string) => ({ role, actor: "user:a@x.test", workspace: { id: "ten_1", name: "Acme" }, user: { id: "u1", email: "a@x.test", name: null }, workspaces: [{ id: "ten_1", name: "Acme", role }] });
const settings = (o: Record<string, unknown> = {}) => ({ enabled: true, provider: null, model: null, runs_per_day: 20, tokens_per_day: 200000, used_today: { runs: 1, tokens: 900 }, stored_keys: ["openai"], can_run: true, blocked_because: null, data_notice: "Runs send masked event excerpts to your own model provider, using your own key and quota.", ...o });
const run = (o: Record<string, unknown> = {}) => ({ id: "run_1", kind: "goal", goal: "Stop the repeated injection", status: "done", requested_by: "user:a@x.test", provider: "openai", model: "gpt-x", steps: [{ n: 1, tool: "preview_rule", args: { rule: "block prompt injection in tool output" }, result_chars: 300, ms: 12, note: null }], answer: "I proposed a rule; it would change 4 events.", proposal_ids: ["prop_1"], error: null, tokens_in: 180, tokens_out: 40, created_at: "2026-12-09T05:20:00+00:00", finished_at: "2026-12-09T05:20:05+00:00", ...o });
const today = (o: Record<string, unknown> = {}) => ({ checks_24h: 40, acted_24h: 9, acted_per_day_before: 2, by_action: {}, by_check: {}, needs_decision: { holds: 2, proposals: 3, labels: 0, proposal_kinds: { agent_rule: 1, incident: 2 } }, notes: [{ level: "warn", text: "The guard acted on 9 checks in the last 24 hours, against about 2 a day before.", link: "/" }], briefing: null, agent: settings(), ...o });
const app = (ui: React.ReactElement) => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AuthProvider><AgentProvider>{ui}</AgentProvider></AuthProvider></MemoryRouter>);

it("today shows what needs a decision, what changed, and works with no briefing", async () => {
  mockApi({ "GET /v1/me": () => me("reviewer"), "GET /v1/today": () => today(), "GET /v1/agent/settings": () => settings() });
  app(<Today />);
  expect(await screen.findByText(/held tool calls?/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Review in Approvals" })).toHaveAttribute("href", "/approvals");
  expect(screen.getByText(/1 agent-proposed rules, 2 incident write-ups/)).toBeInTheDocument();
  expect(screen.getByText(/against about 2 a day before/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Write a briefing" })).toBeEnabled();
});

it("today for a viewer: facts only, no way to start the agent", async () => {
  mockApi({ "GET /v1/me": () => me("viewer"), "GET /v1/today": () => today(), "GET /v1/agent/settings": () => settings() });
  app(<Today />);
  await screen.findByText(/held tool calls?/);
  expect(screen.getByRole("button", { name: "Ask the agent" })).toBeDisabled();
  expect(screen.getByText(/needs a reviewer or owner/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /briefing/ })).toBeNull();
});

it("today explains why the agent is off, and the rest still works", async () => {
  const off = settings({ enabled: false, can_run: false, blocked_because: "agents are switched off for this workspace (Setup → Dashboard agent)" });
  mockApi({ "GET /v1/me": () => me("owner"), "GET /v1/today": () => today({ agent: off, needs_decision: { holds: 0, proposals: 0, labels: 0, proposal_kinds: {} }, notes: [] }), "GET /v1/agent/settings": () => off });
  app(<Today />);
  expect(await screen.findByText(/Nothing is waiting/)).toBeInTheDocument();
  expect(screen.getByText(/Agents are switched off/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Write a briefing" })).toBeDisabled();
});

it("goal box: reviewer states a goal, it runs, shows the answer, steps and that nothing changed until approval", async () => {
  let polls = 0;
  const calls = mockApi({ "GET /v1/me": () => me("reviewer"), "GET /v1/today": () => today(), "GET /v1/agent/settings": () => settings(),
    "POST /v1/agent/runs": () => ({ run_id: "run_1", status: "queued" }),
    "GET /v1/agent/runs/run_1": () => (polls++ < 1 ? run({ status: "running", answer: null, steps: [], proposal_ids: [] }) : run()) });
  app(<Today />);
  await userEvent.click(await screen.findByRole("button", { name: "Ask the agent" }));
  const dlg = await screen.findByRole("dialog", { name: "Ask the agent" });
  const go = within(dlg).getByRole("button", { name: "Run" });
  expect(go).toBeDisabled();
  await userEvent.type(within(dlg).getByLabelText("Your goal"), "Stop the repeated injection");
  await userEvent.click(go);
  expect(await within(dlg).findByText(/I proposed a rule/, {}, { timeout: 5000 })).toBeInTheDocument();
  expect(within(dlg).getByText(/1 proposal for you|left 1 proposal/)).toBeInTheDocument();
  expect(within(dlg).getByText(/Nothing has changed until a person approves/)).toBeInTheDocument();
  expect(within(dlg).getByText(/Dry-ran a rule on the last 7 days/)).toBeInTheDocument();
  expect(within(dlg).getByText(/own model provider/)).toBeInTheDocument();
  expect(calls.find((c) => c.url === "/v1/agent/runs")?.body).toEqual({ goal: "Stop the repeated injection" });
});

it("goal box shows the server's reason when a run can't start", async () => {
  mockApi({ "GET /v1/me": () => me("reviewer"), "GET /v1/today": () => today(), "GET /v1/agent/settings": () => settings(),
    "POST /v1/agent/runs": () => ({ __status: 409, body: { detail: "can't run the agent: the daily limit of 20 agent runs is used up" } }) });
  app(<Today />);
  await userEvent.click(await screen.findByRole("button", { name: "What needs my attention?" }));
  const dlg = await screen.findByRole("dialog");
  expect(within(dlg).getByLabelText("Your goal")).toHaveValue("What needs my attention?");
  await userEvent.click(within(dlg).getByRole("button", { name: "Run" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(/daily limit of 20/);
});

it("helper button on an approval opens the goal box with a prefilled question; hidden for viewers", async () => {
  const hold = { id: "hold_1", event_id: "e", request_id: "req_9", tool_name: "refund_order", tool_args_masked: { amount: 450 }, reasons: ["over limit"], status: "pending", created_at: "2026-12-09T05:20:00+00:00", decided_by: null };
  const routes = (role: string) => ({ "GET /v1/me": () => me(role), "GET /v1/holds": (_b: unknown, u: string) => (u.includes("pending") ? [hold] : []), "GET /v1/agent/settings": () => settings() });
  mockApi(routes("reviewer"));
  const first = app(<Approvals />);
  await userEvent.click(await screen.findByRole("button", { name: "Why was this held?" }));
  expect((within(await screen.findByRole("dialog")).getByLabelText("Your goal") as HTMLTextAreaElement).value).toContain("hold_1 (refund_order)");
  first.unmount();
  mockApi(routes("viewer"));
  app(<Approvals />);
  await screen.findByRole("article", { name: "Hold for refund_order" });
  expect(screen.queryByRole("button", { name: "Why was this held?" })).toBeNull();
});

it("setup: owner switches the agent on, sets limits, sees the data notice", async () => {
  let s = settings({ enabled: false, can_run: false, blocked_because: "off" });
  const calls = mockApi({ "GET /v1/me": () => me("owner"), "GET /v1/agent/settings": () => s, "GET /v1/keys": () => [], "GET /v1/provider-keys": () => ({ encryption_configured: true, keys: [] }),
    "PUT /v1/agent/settings": (b) => { s = settings({ ...s, ...(b as { enabled?: boolean }), enabled: (b as { enabled?: boolean }).enabled ?? s.enabled }); return s; } });
  app(<Setup />);
  const sw = await screen.findByRole("switch", { name: /Allow the dashboard agent/ });
  expect(sw).not.toBeChecked();
  expect(screen.getByText(/your own model provider/)).toBeInTheDocument();
  await userEvent.click(sw);
  expect(await screen.findByText("Dashboard agent is on.")).toBeInTheDocument();
  expect(calls.find((c) => c.method === "PUT" && c.url === "/v1/agent/settings")?.body).toEqual({ enabled: true });
  const runs = screen.getByLabelText("Runs per day");
  await userEvent.clear(runs); await userEvent.type(runs, "5"); await userEvent.tab();
  await waitFor(() => expect(calls.some((c) => c.method === "PUT" && JSON.stringify(c.body) === JSON.stringify({ runs_per_day: 5 }))).toBe(true));
});

it("agent runs page lists runs and opens one with its steps and tokens", async () => {
  mockApi({ "GET /v1/me": () => me("viewer"), "GET /v1/agent/runs": () => [run(), run({ id: "run_2", kind: "briefing", goal: "Daily briefing", proposal_ids: [] })] });
  render(<MemoryRouter initialEntries={["/runs/run_1"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AuthProvider><Routes><Route path="/runs/:runId" element={<Runs />} /></Routes></AuthProvider></MemoryRouter>);
  const detail = await screen.findByRole("region", { name: "Run detail" });
  expect(within(detail).getByText(/180 tokens|220 tokens/)).toBeInTheDocument();
  expect(within(detail).getByText(/Dry-ran a rule/)).toBeInTheDocument();
  expect(await screen.findAllByText("Briefing")).not.toHaveLength(0);
  expect(screen.getAllByText(/Stop the repeated injection/).length).toBeGreaterThan(0);
});
