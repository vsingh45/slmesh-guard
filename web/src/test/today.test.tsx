import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../auth";
import { Today } from "../pages/Today";
import { mockApi } from "./helpers";

const me = (role: string) => ({ role, actor: "user:a@x.test", workspace: { id: "ten_1", name: "Acme" }, user: { id: "u1", email: "a@x.test", name: null }, workspaces: [] });
const today = (o: Record<string, unknown> = {}) => ({ checks_24h: 40, acted_24h: 9, acted_per_day_before: 2, by_action: {}, by_check: {}, needs_decision: { holds: 1, proposals: 3, labels: 0, proposal_kinds: { incident: 3 } }, notes: [{ level: "warn", text: "The guard acted on 9 checks in the last 24 hours, against about 2 a day before.", link: "/overview" }], ...o });
const hold = { id: "hold_1", event_id: "e", request_id: "r", tool_name: "refund_order", tool_args_masked: {}, reasons: ["over the limit"], status: "pending", created_at: "2026-12-09T05:20:00+00:00", decided_by: null };
const base = (role = "owner") => ({ "GET /v1/me": () => me(role), "GET /v1/today": () => today(), "GET /v1/events": () => [], "GET /v1/holds": () => [hold], "GET /v1/inbox": () => [], "GET /v1/redteam": () => [] });
const page = () => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AuthProvider><Today /></AuthProvider></MemoryRouter>);

it("shows what needs a decision and what changed", async () => {
  mockApi(base());
  page();
  expect(await screen.findByText(/held tool calls?/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Review in Approvals" })).toHaveAttribute("href", "/approvals");
  expect(screen.getByText(/3 incident write-ups/)).toBeInTheDocument();
  expect(screen.getByText(/against about 2 a day before/)).toBeInTheDocument();
});

it("says so when nothing is waiting", async () => {
  mockApi({ ...base(), "GET /v1/today": () => today({ needs_decision: { holds: 0, proposals: 0, labels: 0, proposal_kinds: {} }, notes: [] }), "GET /v1/holds": () => [] });
  page();
  expect(await screen.findByText(/Nothing is waiting/)).toBeInTheDocument();
});

it("approves a held call without leaving the page", async () => {
  const calls = mockApi({ ...base(), "POST /v1/holds/hold_1/approve": () => ({ status: "approved", retry_with_header: null }) });
  page();
  const card = await screen.findByRole("article", { name: "Decide refund_order" });
  await userEvent.click(within(card).getByRole("button", { name: "Approve" }));
  expect(await screen.findByText(/Approved\. The retry header/)).toBeInTheDocument();
  expect(calls.some((c) => c.method === "POST" && c.url === "/v1/holds/hold_1/approve")).toBe(true);
});

it("answers a question inline", async () => {
  const calls = mockApi({ ...base(), "POST /v1/ask": () => ({ question: "How many?", answer: "Four were blocked.", intent: "count", evidence: [], range: "the last 7 days", understood: true }) });
  page();
  await userEvent.type(await screen.findByLabelText("Ask about your traffic"), "How many?");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText("Four were blocked.")).toBeInTheDocument();
  expect(calls.find((c) => c.url === "/v1/ask")?.body).toEqual({ question: "How many?" });
});

it("runs the ops agent and reports what it found", async () => {
  mockApi({ ...base(), "POST /v1/inbox/scan": () => ({ job_id: "job_1" }), "GET /v1/jobs/job_1": () => ({ id: "job_1", status: "done", result: { proposals_created: { incident: 2 } }, error: null }) });
  page();
  await userEvent.click(await screen.findByRole("button", { name: "Scan now" }));
  expect(await screen.findByText("Found 2 new suggestions for you.", {}, { timeout: 4000 })).toBeInTheDocument();
});

it("a viewer can watch but not run or decide anything", async () => {
  mockApi(base("viewer"));
  page();
  await screen.findByText(/held tool calls?/);
  expect(screen.queryByRole("button", { name: "Scan now" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});
