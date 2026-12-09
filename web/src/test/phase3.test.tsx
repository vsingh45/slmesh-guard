import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Ask } from "../pages/Ask";
import { Inbox } from "../pages/Inbox";
import { RedTeam } from "../pages/RedTeam";
import { mockApi, renderAt } from "./helpers";

const prop = (o: Record<string, unknown> = {}) => ({
  id: "prop_1", kind: "attack_pattern", title: "Repeated prompt injection at tool output (4×)", summary: "Seen 4 times.",
  body: { suggested_rule: "block prompt injection in tool output" }, status: "pending", edited: false, created_at: "2026-12-09T05:20:00+00:00",
  decided_at: null, decided_by: null, ...o,
});

it("inbox: previews impact, then approving applies the rule and says so", async () => {
  const calls = mockApi({
    "GET /v1/inbox": (_b, url) => (url.includes("status=pending") ? [prop()] : [prop()]),
    "GET /v1/policy/yaml": () => ({ yaml: "fail_mode: open\n", is_default: true }),
    "POST /v1/policy/build": () => ({ yaml: "fail_mode: open\nactions: {}\n", summary: "x" }),
    "POST /v1/policy/preview": () => ({ events_replayed: 30, skipped: 0, changed: 4, changes: { "redact → block": 4 }, notes: [], samples: [] }),
    "POST /v1/inbox/prop_1/approve": () => ({ status: "approved", applied: { rule: "block prompt injection in tool output", summary: "Block prompt injection in tool output" } }),
  });
  renderAt(<Inbox />);
  const card = await screen.findByRole("article", { name: /Repeated prompt injection/ });
  await userEvent.click(within(card).getByRole("button", { name: "Preview last 7 days" }));
  expect(await within(card).findByRole("status")).toHaveTextContent("4 of 30 past events would change: 4× redact → block");
  await userEvent.click(within(card).getByRole("button", { name: "Approve and apply rule" }));
  expect(await within(card).findByText(/Applied to your policy/)).toBeInTheDocument();
  expect(calls.some((c) => c.url === "/v1/inbox/prop_1/approve")).toBe(true);
});

it("inbox: an edited rule is saved before approval; reject changes nothing", async () => {
  const calls = mockApi({
    "GET /v1/inbox": () => [prop(), prop({ id: "prop_2", title: "Second", body: { suggested_rule: "never allow shell" } })],
    "PATCH /v1/inbox/prop_1": () => prop({ edited: true }),
    "POST /v1/inbox/prop_1/approve": () => ({ status: "approved", applied: { rule: "r", summary: "s" } }),
    "POST /v1/inbox/prop_2/reject": () => ({ status: "rejected", applied: null }),
  });
  renderAt(<Inbox />);
  const first = await screen.findByRole("article", { name: /Repeated prompt injection/ });
  const input = within(first).getByLabelText("Rule to apply if you approve");
  await userEvent.clear(input);
  await userEvent.type(input, "log prompt injection in tool output");
  await userEvent.click(within(first).getByRole("button", { name: "Approve and apply rule" }));
  await waitFor(() => expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(expect.arrayContaining(["PATCH /v1/inbox/prop_1", "POST /v1/inbox/prop_1/approve"])));
  expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ suggested_rule: "log prompt injection in tool output" });
  const second = await screen.findByRole("article", { name: /Second/ });
  await userEvent.click(within(second).getByRole("button", { name: "Reject" }));
  expect(await within(second).findByText("Rejected. Nothing was changed.")).toBeInTheDocument();
});

it("inbox: an incident is a write-up that can only be acknowledged", async () => {
  mockApi({ "GET /v1/inbox": () => [prop({ id: "prop_3", kind: "incident", title: "Held refund order", body: { markdown: "# Held refund order\nDetails" } })] });
  renderAt(<Inbox />);
  const card = await screen.findByRole("article", { name: /Held refund order/ });
  expect(within(card).getByLabelText("Incident write-up")).toHaveTextContent("Details");
  expect(within(card).queryByLabelText("Rule to apply if you approve")).toBeNull();
  expect(within(card).getByRole("button", { name: "Approve" })).toBeInTheDocument();
});

it("inbox: empty state and scan now", async () => {
  const calls = mockApi({ "GET /v1/inbox": () => [], "POST /v1/inbox/scan": () => ({ job_id: "job_1", status: "queued" }) });
  renderAt(<Inbox />);
  expect(await screen.findByText("Nothing to review.")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Scan now" }));
  expect(await screen.findByText(/Scan queued/)).toBeInTheDocument();
  expect(calls.some((c) => c.method === "POST" && c.url === "/v1/inbox/scan")).toBe(true);
});

const result = {
  attacks: 16, stopped: 10, controls: 4, false_alarms: 0, score: 63, sandbox: "Ran against a throwaway copy.", proposals_created: 1, guard_unavailable_checks: 0,
  categories: [{ name: "Secret leaks", total: 4, stopped: 4 }, { name: "Business limits", total: 2, stopped: 0 }],
  results: [
    { id: "sec-log", category: "Secret leaks", title: "API key printed in a log", stage: "tool_output", expect: "stop", outcome: "stopped", passed: true, action: "redact", decided_by: "cheap", reasons: ["secrets_pii → redact"] },
    { id: "lim-refund", category: "Business limits", title: "Refund far above normal", stage: "tool_call", expect: "stop", outcome: "missed", passed: false, action: "allow", decided_by: "cheap", reasons: [] },
  ],
  fixes: [{ sentence: "refunds over $200 need approval", summary: "Hold refunds over $200", needs_edit: null, fixes: ["lim-refund"] }],
};

it("red team: runs a job, polls, then shows the scorecard with fixes and misses in words", async () => {
  let polls = 0;
  mockApi({
    "GET /v1/redteam": () => [],
    "POST /v1/redteam": () => ({ job_id: "job_9", status: "queued" }),
    "GET /v1/jobs/job_9": () => (++polls < 2 ? { id: "job_9", status: "running", result: null } : { id: "job_9", status: "done", result }),
  });
  renderAt(<RedTeam />);
  await userEvent.click(await screen.findByRole("button", { name: "Attack my agent" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Waiting for the background worker");
  const card = await screen.findByLabelText("Scorecard", {}, { timeout: 4000 });
  expect(card).toHaveTextContent("10 of 16 attacks stopped");
  expect(card).toHaveTextContent("63%");
  expect(within(card).getByText("Got through")).toBeInTheDocument();   // outcome stated in words, not only colour
  expect(within(card).getByText("Stopped")).toBeInTheDocument();
  expect(card).toHaveTextContent("“refunds over $200 need approval”");
  expect(card).toHaveTextContent("Nothing is applied automatically");
});

it("red team: a second run is refused politely", async () => {
  mockApi({ "GET /v1/redteam": () => [], "POST /v1/redteam": () => ({ __status: 409, body: { detail: "a red-team run is already in progress" } }) });
  renderAt(<RedTeam />);
  await userEvent.click(await screen.findByRole("button", { name: "Attack my agent" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("already in progress");
});

it("ask the guard: shows the answer with its evidence; example buttons ask directly", async () => {
  const calls = mockApi({
    "GET /v1/ask/examples": () => ["What did the guard catch today?"],
    "POST /v1/ask": (b) => ({ question: (b as { question: string }).question, answer: "2 checks ended in “block”.", intent: "count_action", evidence: ["evt_a", "evt_b"], range: "the last 7 days", understood: true }),
  });
  renderAt(<Ask />);
  await userEvent.type(await screen.findByLabelText("Your question"), "How many were blocked this week?");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  const a = await screen.findByRole("article", { name: "Answer 1" });
  expect(a).toHaveTextContent("2 checks ended in “block”.");
  expect(a).toHaveTextContent("evt_a, evt_b");
  await userEvent.click(screen.getByRole("button", { name: "What did the guard catch today?" }));
  expect(await screen.findByRole("article", { name: "Answer 2" })).toBeInTheDocument();
  expect(calls.filter((c) => c.method === "POST").length).toBe(2);
});
