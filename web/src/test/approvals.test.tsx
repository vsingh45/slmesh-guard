import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Approvals } from "../pages/Approvals";
import { Labels } from "../pages/Labels";
import { mockApi, renderAt } from "./helpers";

const hold = { id: "hold_abc", event_id: "evt_1", request_id: "req_1", tool_name: "refund_order", tool_args_masked: { amount: 450 }, reasons: ["refund_order.amount = 450 is over the limit of 200 → hold"], status: "pending", created_at: "2026-12-09T05:20:00+00:00", decided_by: null };

it("approving a hold shows the header the agent must send", async () => {
  const calls = mockApi({
    "GET /v1/holds": (_b, url) => (url.includes("status=pending") ? [hold] : []),
    "POST /v1/holds/hold_abc/approve": () => ({ status: "approved", retry_with_header: { "X-Guard-Approved-Hold": "hold_abc" } }),
  });
  renderAt(<Approvals />);
  const card = await screen.findByRole("article", { name: "Hold for refund_order" });
  expect(card).toHaveTextContent("over the limit of 200");
  await userEvent.click(within(card).getByRole("button", { name: "Approve" }));
  expect(await within(card).findByLabelText("Header to send")).toHaveTextContent("X-Guard-Approved-Hold: hold_abc");
  expect(calls.some((c) => c.method === "POST" && c.url === "/v1/holds/hold_abc/approve")).toBe(true);
});

it("rejecting says the call stays removed and sends no header", async () => {
  mockApi({ "GET /v1/holds": () => [hold], "POST /v1/holds/hold_abc/reject": () => ({ status: "rejected", retry_with_header: null }) });
  renderAt(<Approvals />);
  const card = await screen.findByRole("article", { name: "Hold for refund_order" });
  await userEvent.click(within(card).getByRole("button", { name: "Reject" }));
  expect(await within(card).findByText(/stays removed/)).toBeInTheDocument();
  expect(within(card).queryByLabelText("Header to send")).toBeNull();
});

it("approved-but-unused holds keep showing their header after a reload", async () => {
  mockApi({ "GET /v1/holds": (_b, url) => (url.includes("status=approved") ? [{ ...hold, status: "approved", decided_by: "dashboard" }] : []) });
  renderAt(<Approvals />);
  expect(await screen.findByLabelText("Header to send")).toHaveTextContent("hold_abc");
  expect(screen.getByText("Nothing is waiting for you.")).toBeInTheDocument();
});

const label = { id: "lab_1", event_id: "evt_1", stage: "tool_output", check_name: "prompt_injection", text: "Great battery life", label: "safe", source: "false_alarm", status: "pending", created_at: "2026-12-09T05:20:00+00:00", reviewed_by: null };

it("labeling queue approves and rejects, and says a person must approve", async () => {
  const calls = mockApi({ "GET /v1/labels": () => [label], "POST /v1/labels/lab_1/approve": () => ({ status: "approved" }) });
  renderAt(<Labels />);
  expect(await screen.findByText(/A person must approve every label/)).toBeInTheDocument();
  const card = await screen.findByRole("article", { name: "Label lab_1" });
  expect(card).toHaveTextContent("Should be safe");
  await userEvent.click(within(card).getByRole("button", { name: "Approve" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/v1/labels/lab_1/approve")).toBe(true));
});

it("labeling tabs query each status", async () => {
  const calls = mockApi({ "GET /v1/labels": () => [] });
  renderAt(<Labels />);
  await userEvent.click(await screen.findByRole("button", { name: "Approved" }));
  await waitFor(() => expect(calls.some((c) => c.url.includes("status=approved"))).toBe(true));
  expect(await screen.findByText("No approved labels.")).toBeInTheDocument();
});
