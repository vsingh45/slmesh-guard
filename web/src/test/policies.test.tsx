import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Policies } from "../pages/Policies";
import { mockApi, renderAt } from "./helpers";

const YAML0 = "fail_mode: open\n";
const YAML1 = "fail_mode: open\ntools:\n  limits:\n  - {tool: refund_order, argument: amount, max: 200.0, action: hold}\n";
const preview = { events_replayed: 40, skipped: 2, changed: 3, changes: { "allow → hold": 3 }, notes: ["Outside-email rules can't be replayed: addresses are masked in stored events."],
  samples: [{ event_id: "evt_9", stage: "tool_call", agent: "bot", excerpt: "refund_order({amount: 450})", was: "allow", would_be: "hold", reasons: ["refund_order.amount = 450 is over the limit of 200 → hold"] }] };

function routes(over: Record<string, (b: unknown, u: string) => unknown> = {}) {
  return {
    "GET /v1/policy/yaml": () => ({ yaml: YAML0, is_default: false }),
    "POST /v1/policy/validate": (b: unknown) => (String(b).includes("bad") ? { valid: false, error: "YAML error: could not parse", line: 3, warnings: [] } : { valid: true, error: null, line: null, warnings: String(b).includes("typo") ? ["Unknown setting 'typo' is ignored."] : [] }),
    "POST /v1/policy/build": () => ({ yaml: YAML1, summary: "refund_order with amount over 200 will be held for a person to approve." }),
    "POST /v1/policy/preview": () => preview,
    "PUT /v1/policy": () => ({ status: "saved" }),
    ...over,
  };
}

it("plain-English rule writes YAML into the editor", async () => {
  const calls = mockApi(routes());
  renderAt(<Policies />);
  const editor = await screen.findByLabelText("Edit the policy");
  await waitFor(() => expect(editor).toHaveValue(YAML0));
  await userEvent.type(screen.getByLabelText("Rule"), "refunds over $200 need approval");
  await userEvent.click(screen.getByRole("button", { name: "Add rule to YAML" }));
  await waitFor(() => expect(editor).toHaveValue(YAML1));
  expect(await screen.findByText(/will be held for a person/)).toBeInTheDocument();
  expect(calls.find((c) => c.url === "/v1/policy/build")?.body).toEqual({ sentence: "refunds over $200 need approval", base_yaml: YAML0 });
});

it("cannot save until the 7-day impact has been previewed, then saves", async () => {
  const calls = mockApi(routes());
  renderAt(<Policies />);
  const editor = await screen.findByLabelText("Edit the policy");
  await waitFor(() => expect(editor).toHaveValue(YAML0));
  const save = screen.getByRole("button", { name: "Save policy" });
  expect(save).toBeDisabled();
  await userEvent.type(screen.getByLabelText("Rule"), "refunds over $200 need approval");
  await userEvent.click(screen.getByRole("button", { name: "Add rule to YAML" }));
  await screen.findByText("Valid policy.");
  expect(save).toBeDisabled();
  expect(screen.getByText("Preview the impact first.")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Preview impact" }));
  expect(await screen.findByText(/would have gone differently/)).toHaveTextContent("3 of 40");
  expect(screen.getByText("3 × allow → hold")).toBeInTheDocument();
  expect(screen.getByText(/can't be replayed/)).toBeInTheDocument();
  expect(save).toBeEnabled();
  await userEvent.click(save);
  expect(await screen.findByText(/Saved/)).toBeInTheDocument();
  expect(calls.find((c) => c.method === "PUT")?.body).toBe(YAML1);
});

it("editing after a preview makes the preview out of date and blocks saving", async () => {
  mockApi(routes());
  renderAt(<Policies />);
  const editor = await screen.findByLabelText("Edit the policy");
  await waitFor(() => expect(editor).toHaveValue(YAML0));
  await userEvent.type(editor, "x: 1\n");
  await screen.findByText("Valid policy.");
  await userEvent.click(screen.getByRole("button", { name: "Preview impact" }));
  await screen.findByText(/would have gone differently/);
  expect(screen.getByRole("button", { name: "Save policy" })).toBeEnabled();
  await userEvent.type(editor, "y: 2");
  expect(await screen.findByText(/Out of date/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save policy" })).toBeDisabled();
});

it("shows validation errors with the line, and warnings for typos", async () => {
  mockApi(routes());
  renderAt(<Policies />);
  const editor = await screen.findByLabelText("Edit the policy");
  await waitFor(() => expect(editor).toHaveValue(YAML0));
  await userEvent.type(editor, "typo: 1\n");
  expect(await screen.findByText("Unknown setting 'typo' is ignored.")).toBeInTheDocument();
  await userEvent.type(editor, "bad");
  expect(await screen.findByText(/could not parse \(line 3\)/)).toBeInTheDocument();
  expect(editor).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("button", { name: "Preview impact" })).toBeDisabled();
});

it("an unrecognised rule shows the hint instead of changing the YAML", async () => {
  mockApi(routes({ "POST /v1/policy/build": () => ({ __status: 422, body: { detail: "I couldn't turn that into a rule." } }) }));
  renderAt(<Policies />);
  const editor = await screen.findByLabelText("Edit the policy");
  await waitFor(() => expect(editor).toHaveValue(YAML0));
  await userEvent.type(screen.getByLabelText("Rule"), "be nicer");
  await userEvent.click(screen.getByRole("button", { name: "Add rule to YAML" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("couldn't turn that into a rule");
  expect(editor).toHaveValue(YAML0);
});

it("suggests rules from an event opened via 'Add policy rule'", async () => {
  mockApi(routes({ "GET /v1/policy/suggest": () => ({ sentences: ["always ask a person before shell"], examples: [] }) }));
  renderAt(<Policies />, "/policies?event=evt_1");
  await userEvent.click(await screen.findByRole("button", { name: "always ask a person before shell" }));
  expect(screen.getByLabelText("Rule")).toHaveValue("always ask a person before shell");
});
