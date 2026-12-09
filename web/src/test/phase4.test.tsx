import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../auth";
import { Approvals } from "../pages/Approvals";
import { Audit } from "../pages/Audit";
import { DataPrivacy } from "../pages/DataPrivacy";
import { Inbox } from "../pages/Inbox";
import { Setup } from "../pages/Setup";
import { Team } from "../pages/Team";
import { mockApi, renderAt } from "./helpers";

const me = (role: string) => ({ role, actor: "user:a@x.test", workspace: { id: "ten_1", name: "Acme" }, user: { id: "u1", email: "a@x.test", name: null }, workspaces: [{ id: "ten_1", name: "Acme", role }] });
const asRole = (ui: React.ReactElement) => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AuthProvider>{ui}</AuthProvider></MemoryRouter>);

const hold = { id: "hold_1", event_id: "e", request_id: "r", tool_name: "refund_order", tool_args_masked: { amount: 450 }, reasons: ["over limit"], status: "pending", created_at: "2026-12-09T05:20:00+00:00", decided_by: null };

it("a viewer sees held actions but no approve button", async () => {
  mockApi({ "GET /v1/me": () => me("viewer"), "GET /v1/holds": (_b, u) => (u.includes("pending") ? [hold] : []) });
  asRole(<Approvals />);
  const card = await screen.findByRole("article", { name: "Hold for refund_order" });
  expect(await within(card).findByText(/view-only access/)).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Approve" })).toBeNull();
});

it("a reviewer can approve holds but can't apply a policy rule from the inbox", async () => {
  const prop = { id: "p1", kind: "attack_pattern", title: "Repeated injection", summary: "s", body: { suggested_rule: "block prompt injection in tool output" }, status: "pending", edited: false, created_at: "2026-12-09T05:20:00+00:00", decided_at: null, decided_by: null };
  mockApi({ "GET /v1/me": () => me("reviewer"), "GET /v1/inbox": () => [prop] });
  asRole(<Inbox />);
  const card = await screen.findByRole("article", { name: /Repeated injection/ });
  expect(await within(card).findByText(/Only an owner can apply a rule/)).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Approve and apply rule" })).toBeDisabled();
  expect(within(card).getByRole("button", { name: "Reject" })).toBeEnabled();
});

const members = [{ id: "u1", email: "a@x.test", name: null, role: "owner", created_at: "2026-12-01T00:00:00+00:00" }, { id: "u2", email: "b@x.test", name: null, role: "viewer", created_at: "2026-12-02T00:00:00+00:00" }];

it("team: changes a role, adds a person, removes one only after a second click", async () => {
  const calls = mockApi({ "GET /v1/me": () => me("owner"), "GET /v1/members": () => members,
    "PATCH /v1/members/u2": () => ({}), "POST /v1/members": () => ({}), "DELETE /v1/members/u2": () => ({}) });
  asRole(<Team />);
  await userEvent.selectOptions(await screen.findByLabelText("Role for b@x.test"), "reviewer");
  expect(await screen.findByText("b@x.test is now reviewer.")).toBeInTheDocument();
  expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ role: "reviewer" });
  await userEvent.type(screen.getByLabelText("Email"), "new@x.test");
  await userEvent.type(screen.getByLabelText(/First password/), "a long first password");
  await userEvent.click(screen.getByRole("button", { name: "Add person" }));
  await waitFor(() => expect(calls.find((c) => c.method === "POST")!.body).toEqual({ email: "new@x.test", role: "reviewer", password: "a long first password" }));
  await userEvent.click(screen.getByRole("button", { name: "Remove b@x.test" }));
  expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "Yes, remove b@x.test" }));
  await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/v1/members/u2")).toBe(true));
});

it("team: shows the server's refusal to remove the last owner", async () => {
  mockApi({ "GET /v1/me": () => me("owner"), "GET /v1/members": () => members, "DELETE /v1/members/u1": () => ({ __status: 409, body: { detail: "a workspace needs at least one owner" } }) });
  asRole(<Team />);
  await userEvent.click(await screen.findByRole("button", { name: "Remove a@x.test" }));
  await userEvent.click(screen.getByRole("button", { name: "Yes, remove a@x.test" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("at least one owner");
});

it("audit log lists who did what and filters by area", async () => {
  const calls = mockApi({ "GET /v1/audit": () => [{ id: "a1", actor: "user:rev@x.test", action: "hold.approve", target: "hold_1", detail: {}, at: "2026-12-09T05:20:00+00:00" },
    { id: "a2", actor: "user:own@x.test", action: "policy.update", target: null, detail: { detail_len: 120 }, at: "2026-12-09T05:21:00+00:00" }] });
  renderAt(<Audit />);
  expect(await screen.findByText("user:rev@x.test")).toBeInTheDocument();
  expect(screen.getByText("policy.update")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Approvals" }));
  await waitFor(() => expect(calls.some((c) => c.url.includes("action=hold"))).toBe(true));
});

const data = { training_opt_in: false, retention_days: 90, retention_note: "Older events are deleted daily.", counts: { events: 12, holds: 1 } };

it("data & privacy: retention, training switch (off by default), and delete needs the workspace name", async () => {
  const calls = mockApi({ "GET /v1/me": () => me("owner"), "GET /v1/data": () => data, "PUT /v1/data": () => ({ ...data, training_opt_in: true }),
    "DELETE /v1/data": () => ({ deleted: { events: 12 }, workspace_removed: false, note: "" }) });
  asRole(<DataPrivacy />);
  const sw = await screen.findByRole("switch", { name: /used for training/ });
  expect(sw).not.toBeChecked();
  await userEvent.click(sw);
  await waitFor(() => expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ training_opt_in: true }));
  const days = screen.getByLabelText("Keep events for (days)");
  await userEvent.clear(days); await userEvent.type(days, "30");
  await userEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
  await waitFor(() => expect(calls.filter((c) => c.method === "PUT")[1].body).toEqual({ retention_days: 30 }));
  const del = screen.getByRole("button", { name: "Delete data" });
  expect(del).toBeDisabled();
  await userEvent.type(screen.getByLabelText(/Type the workspace name/), "Acme");
  expect(del).toBeEnabled();
  await userEvent.click(del);
  expect(await screen.findByText("Your data was deleted.")).toBeInTheDocument();
  expect(calls.find((c) => c.method === "DELETE")!.body).toEqual({ confirm: "Acme", everything: false });
});

it("setup: stores a provider key, never shows it back, and explains when encryption is missing", async () => {
  let stored = false;
  const calls = mockApi({ "GET /v1/keys": () => [], "GET /v1/provider-keys": () => ({ encryption_configured: true, keys: [
    { provider: "openai", stored, last4: stored ? "0042" : null, saved_at: null }, { provider: "anthropic", stored: false, last4: null, saved_at: null }] }),
    "PUT /v1/provider-keys/openai": () => { stored = true; return {}; } });
  renderAt(<Setup />);
  const input = await screen.findByLabelText("openai API key");
  await userEvent.type(input, "sk-proj-SECRET0042");
  await userEvent.click(within(input.closest(".row")!.parentElement!).getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Stored · ends 0042")).toBeInTheDocument();
  expect(screen.getByLabelText("openai API key")).toHaveValue("");              // cleared after saving
  expect(document.body.textContent).not.toContain("SECRET0042");
  expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ key: "sk-proj-SECRET0042" });
});

it("setup: without a master key the save button is off and the page says why", async () => {
  mockApi({ "GET /v1/keys": () => [], "GET /v1/provider-keys": () => ({ encryption_configured: false, keys: [{ provider: "openai", stored: false, last4: null, saved_at: null }, { provider: "anthropic", stored: false, last4: null, saved_at: null }] }) });
  renderAt(<Setup />);
  expect(await screen.findByText(/Encryption isn’t set up/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("openai API key"), "sk-whatever-123456");
  expect(screen.getAllByRole("button", { name: "Save" })[0]).toBeDisabled();
});
