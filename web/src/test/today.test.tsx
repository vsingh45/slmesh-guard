import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { Today } from "../pages/Today";
import { mockApi } from "./helpers";

const today = (o: Record<string, unknown> = {}) => ({ checks_24h: 40, acted_24h: 9, acted_per_day_before: 2, by_action: {}, by_check: {}, needs_decision: { holds: 2, proposals: 3, labels: 0, proposal_kinds: { incident: 3 } }, notes: [{ level: "warn", text: "The guard acted on 9 checks in the last 24 hours, against about 2 a day before.", link: "/overview" }], ...o });
const page = () => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Today /></MemoryRouter>);

it("shows what needs a decision and what changed", async () => {
  mockApi({ "GET /v1/today": () => today() });
  page();
  expect(await screen.findByText(/held tool calls?/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Review in Approvals" })).toHaveAttribute("href", "/approvals");
  expect(screen.getByText(/3 incident write-ups/)).toBeInTheDocument();
  expect(screen.getByText(/against about 2 a day before/)).toBeInTheDocument();
});

it("says so when nothing is waiting", async () => {
  mockApi({ "GET /v1/today": () => today({ needs_decision: { holds: 0, proposals: 0, labels: 0, proposal_kinds: {} }, notes: [] }) });
  page();
  expect(await screen.findByText(/Nothing is waiting/)).toBeInTheDocument();
});
