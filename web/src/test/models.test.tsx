import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Models } from "../pages/Models";
import { mockApi, renderAt } from "./helpers";

const job = { id: "mdl_1", stage: "text", status: "ready", labels_used: 12, labels_skipped: 0, version: "guard-text-1", result: { verdict: "ADOPT", failed: [], before: { caught: 3, false_alarms: 4 }, after: { caught: 3, false_alarms: 1 } }, note: null, requested_by: "a@b.c", requested_at: "2026-12-24T05:20:00+00:00", released_by: null, released_at: null };
const view = (jobs: unknown[], usable = 12) => ({ live_version: "guard-deberta-3+guard-deberta-5", jobs, labels: { text: { usable, skipped_cut: 2 }, tool_call: { usable: 0, skipped_cut: 0 } } });

it("trains and releases only after a confirmation", async () => {
  const calls = mockApi({ "GET /v1/models": () => view([job]), "POST /v1/models/train": () => ({ status: "requested" }), "POST /v1/models/mdl_1/release": () => ({ status: "release_requested" }) });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  renderAt(<Models />);
  const card = await screen.findByRole("article", { name: "Model guard-text-1" });
  expect(card).toHaveTextContent("false alarms 4 → 1");
  await userEvent.click(screen.getByRole("button", { name: "Train" }));
  await userEvent.click(within(card).getByRole("button", { name: "Release" }));
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  confirm.mockReturnValue(true);
  await userEvent.click(within(card).getByRole("button", { name: "Release" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/v1/models/mdl_1/release")).toBe(true));
});

it("cannot train with no usable mark, and a failed model has no release button", async () => {
  mockApi({ "GET /v1/models": () => view([{ ...job, status: "rejected", result: { verdict: "KEEP CURRENT", failed: ["regression: NotInject (339)"], before: null, after: null } }], 0) });
  renderAt(<Models />);
  expect(await screen.findByText(/Failed: regression: NotInject/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Train" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Release" })).toBeNull();
});
