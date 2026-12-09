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
  const me = (role: string) => ({ role, actor: "user:a@x.test", workspace: { id: "ten_1", name: "Acme" }, user: { id: "u1", email: "a@x.test", name: null }, workspaces: [{ id: "ten_1", name: "Acme", role }] });
  const common = { "GET /v1/stats": () => stats(), "GET /v1/holds": () => [{ id: "h1" }], "GET /v1/events": () => [], "GET /v1/inbox": () => [],
    "GET /v1/guard/model": () => ({ backend: "local-rules", healthy: true, live_version: "local-rules-0", node_share: {}, checks_by_node: {}, unavailable: 0, escalations_today: 0, escalation_daily_cap: 500 }) };

  it("shows the sign-in form when there is no session, and rejects a wrong password", async () => {
    mockApi({ "GET /v1/me": () => ({ __status: 401, body: { detail: "missing" } }), "POST /v1/auth/login": () => ({ __status: 401, body: { detail: "email or password is wrong" } }) });
    shell();
    await userEvent.type(await screen.findByLabelText("Email"), "a@x.test");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password-1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("email or password is wrong");
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });

  it("an owner signs in and sees every section; the CSRF header is sent and no key is kept in the page", async () => {
    let signedIn = false;
    const calls = mockApi({ ...common, "GET /v1/me": () => (signedIn ? me("owner") : { __status: 401, body: { detail: "x" } }),
      "POST /v1/auth/login": () => { signedIn = true; return { ...me("owner"), token: "gs_secret" }; } });
    shell();
    await userEvent.type(await screen.findByLabelText("Email"), "a@x.test");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const nav = await screen.findByRole("navigation", { name: "Main" });
    for (const n of ["Today", "Charts", "Agent trace", "Approvals", "Ops inbox", "Attack my agent", "Ask the guard", "Agent runs", "Labeling", "Policies", "Setup", "Team", "Audit log", "Data & privacy"]) expect(within(nav).getByRole("link", { name: new RegExp(n.replace("&", "\\&")) })).toBeInTheDocument();
    expect(await within(nav).findByLabelText("1 pending")).toBeInTheDocument();
    expect(screen.getByText(/owner in Acme/)).toBeInTheDocument();
    const login = (globalThis.fetch as unknown as { mock: { calls: Array<[string, RequestInit]> } }).mock.calls.find((c) => c[0] === "/v1/auth/login")![1];
    expect((login.headers as Record<string, string>)["X-Requested-With"]).toBe("guard-dashboard");
    expect(JSON.stringify(calls)).not.toContain("gs_secret");   // the token never leaves the HttpOnly cookie
  });

  it("a reload keeps you signed in because the session is in a cookie", async () => {
    mockApi({ ...common, "GET /v1/me": () => me("reviewer") });
    shell();
    expect(await screen.findByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });

  it("a viewer sees no owner-only sections", async () => {
    mockApi({ ...common, "GET /v1/me": () => me("viewer") });
    shell();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    for (const n of ["Setup", "Team", "Audit log", "Data & privacy"]) expect(within(nav).queryByRole("link", { name: new RegExp(n.replace("&", "\\&")) })).toBeNull();
    expect(within(nav).getByRole("link", { name: /Today/ })).toBeInTheDocument();
  });
});
