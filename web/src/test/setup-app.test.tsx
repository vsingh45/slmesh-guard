import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { App } from "../App";
import { setKey } from "../api";
import { AuthProvider } from "../auth";
import { Setup, snippets } from "../pages/Setup";
import { mockApi, renderAt, stats } from "./helpers";

const keys = [{ prefix: "sg_AAAAAAA", created_at: "2026-12-01T00:00:00+00:00", revoked: false }, { prefix: "sg_testkey", created_at: "2026-12-02T00:00:00+00:00", revoked: false }];

it("creates a key, shows it once, and puts it in the snippets", async () => {
  mockApi({ "GET /v1/keys": () => keys, "POST /v1/keys": () => ({ api_key: "sg_NEWKEYVALUE", note: "" }) });
  renderAt(<Setup />);
  await screen.findByText("sg_AAAAAAA…");
  await userEvent.click(screen.getByRole("button", { name: "Create key" }));
  expect(await screen.findByLabelText("New API key")).toHaveTextContent("sg_NEWKEYVALUE");
  expect(screen.getByLabelText("Python setup snippet")).toHaveTextContent('guard_key="sg_NEWKEYVALUE"');
  await userEvent.click(screen.getByRole("button", { name: "TypeScript" }));
  expect(screen.getByLabelText("TypeScript setup snippet")).toHaveTextContent("guardOpenAIOptions");
  await userEvent.click(screen.getByRole("button", { name: "curl" }));
  expect(screen.getByLabelText("curl setup snippet")).toHaveTextContent("/v1/chat/completions");
  await userEvent.click(screen.getByRole("button", { name: "I’ve saved it" }));
  expect(screen.queryByLabelText("New API key")).toBeNull();
});

it("revoking needs a second click and the current session key can't be revoked", async () => {
  const calls = mockApi({ "GET /v1/keys": () => keys, "DELETE /v1/keys/sg_AAAAAAA": () => ({ status: "revoked" }) });
  renderAt(<Setup />);
  await screen.findByText("sg_AAAAAAA…");
  expect(screen.queryByRole("button", { name: "Revoke key sg_testkey" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Revoke key sg_AAAAAAA" }));
  expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "Yes, revoke sg_AAAAAAA" }));
  await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/v1/keys/sg_AAAAAAA")).toBe(true));
});

it("snippets point at the gateway and never contain a provider key", () => {
  const s = snippets("https://guard.example.com", "sg_x");
  for (const t of Object.values(s)) { expect(t).toContain("https://guard.example.com"); expect(t).not.toMatch(/sk-[A-Za-z0-9]{10,}/); }
});

describe("sign in", () => {
  const shell = () => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AuthProvider><App /></AuthProvider></MemoryRouter>);
  beforeEach(() => setKey(null));

  it("rejects a bad key and stays on the sign-in form", async () => {
    mockApi({ "GET /v1/stats": () => ({ __status: 401, body: { detail: "unknown or revoked guard API key" } }) });
    shell();
    await userEvent.type(screen.getByLabelText("Workspace API key"), "sg_wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not accepted");
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });

  it("accepts a good key, sends it as a bearer token, and shows the nav with pending approvals", async () => {
    const calls = mockApi({ "GET /v1/stats": () => stats(), "GET /v1/holds": () => [{ id: "h1" }], "GET /v1/events": () => [], "GET /v1/guard/model": () => ({ backend: "local-rules", healthy: true, live_version: "local-rules-0", node_share: {}, checks_by_node: {}, unavailable: 0, escalations_today: 0, escalation_daily_cap: 500 }) });
    shell();
    await userEvent.type(screen.getByLabelText("Workspace API key"), "sg_good");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const nav = await screen.findByRole("navigation", { name: "Main" });
    for (const n of ["Overview", "Agent trace", "Approvals", "Labeling", "Policies", "Setup"]) expect(within(nav).getByRole("link", { name: new RegExp(n) })).toBeInTheDocument();
    expect(await within(nav).findByLabelText("1 pending")).toBeInTheDocument();
    expect(calls.length).toBeGreaterThan(0);
    const f = (globalThis.fetch as unknown as { mock: { calls: Array<[string, RequestInit]> } }).mock.calls[0][1];
    expect((f.headers as Record<string, string>).Authorization).toBe("Bearer sg_good");
  });
});
