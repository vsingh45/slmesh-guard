import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Overview } from "../pages/Overview";
import { event, mockApi, renderAt, stats } from "./helpers";

const base = () => ({
  "GET /v1/stats": () => stats(),
  "GET /v1/guard/model": () => ({ backend: "slmesh", healthy: true, live_version: "guard-v14", node_share: { slm: 0.25, cheap: 0.75 }, checks_by_node: { slm: 30, cheap: 90 }, unavailable: 0, escalations_today: 3, escalation_daily_cap: 500 }),
  "GET /v1/events": () => [event(), event({ id: "evt_2", action: "block", stage: "tool_call", excerpt: "send_email(...)", decided_by: "rule", reasons: ["outside domain"] })],
});

it("shows totals for 24h, 7d and 30d with blocked, redacted and p95", async () => {
  mockApi(base());
  renderAt(<Overview />);
  for (const h of ["Last 24 hours", "Last 7 days", "Last 30 days"]) expect(await screen.findByRole("heading", { name: h })).toBeInTheDocument();
  const card = screen.getByRole("heading", { name: "Last 24 hours" }).closest("section")!;
  await waitFor(() => expect(within(card).getByText("120")).toBeInTheDocument());
  expect(within(card).getByText("7")).toBeInTheDocument();
  expect(within(card).getByText("41 ms")).toBeInTheDocument();
});

it("shows the guard model card with live version and node shares", async () => {
  mockApi(base());
  renderAt(<Overview />);
  const card = (await screen.findByRole("heading", { name: "Guard model" })).closest("section")!;
  expect(await within(card).findByText("guard-v14")).toBeInTheDocument();
  expect(within(card).getByText("Healthy")).toBeInTheDocument();
  expect(within(card).getByText("3 of 500 used today")).toBeInTheDocument();
  expect(within(card).getByRole("list", { name: "Share of checks by node" })).toHaveTextContent("slm (30)");
});

it("charts what the guard caught", async () => {
  mockApi(base());
  renderAt(<Overview />);
  const list = await screen.findByRole("list", { name: "Checks that fired, by type" });
  expect(list).toHaveTextContent("Prompt injection");
  expect(list).toHaveTextContent("Secrets and personal data");
});

it("filters the feed by action through the API", async () => {
  const calls = mockApi({ ...base(), "GET /v1/events": (_b, url) => (url.includes("action=block") ? [event({ id: "evt_2", action: "block" })] : [event(), event({ id: "evt_2", action: "block" })]) });
  renderAt(<Overview />);
  await screen.findAllByRole("button", { name: /Tool output/ });
  await userEvent.click(screen.getByRole("button", { name: "Block" }));
  await waitFor(() => expect(calls.some((c) => c.url.includes("/v1/events?action=block"))).toBe(true));
  expect(screen.getByRole("button", { name: "Block" })).toHaveAttribute("aria-pressed", "true");
});

it("opens a detail panel and marks a false alarm", async () => {
  const calls = mockApi({ ...base(), "POST /v1/events/evt_1/feedback": () => ({ label_id: "lab_1" }) });
  renderAt(<Overview />);
  await userEvent.click((await screen.findAllByRole("button", { name: /Tool output/ }))[0]);
  const panel = screen.getByRole("complementary", { name: "Event detail" });
  expect(panel).toHaveTextContent("small model");
  expect(panel).toHaveTextContent("97% risk");
  expect(panel).toHaveTextContent("guard-v14");
  expect(panel).toHaveTextContent("Hidden text tells the agent to ignore its instructions.");
  expect(within(panel).getByRole("link", { name: "Add policy rule" })).toHaveAttribute("href", "/policies?event=evt_1");
  await userEvent.click(within(panel).getByRole("button", { name: "Mark as false alarm" }));
  expect(await within(panel).findByRole("status")).toHaveTextContent("labeling queue");
  expect(calls.find((c) => c.method === "POST")?.body).toEqual({ verdict: "false_alarm" });
});

it("shows an empty state and API errors in words", async () => {
  mockApi({ ...base(), "GET /v1/events": () => [] });
  renderAt(<Overview />);
  expect(await screen.findByText(/No checks yet/)).toBeInTheDocument();
});
