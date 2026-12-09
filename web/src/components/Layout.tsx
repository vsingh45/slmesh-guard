import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLoad } from "../hooks";

const links: ReadonlyArray<readonly [string, string, ("reviewer" | "owner")?]> = [["/", "Today"], ["/overview", "Charts"], ["/trace", "Agent trace"], ["/approvals", "Approvals"], ["/inbox", "Ops inbox"], ["/redteam", "Attack my agent"], ["/ask", "Ask the guard"], ["/runs", "Agent runs"], ["/labels", "Labeling"], ["/policies", "Policies"], ["/setup", "Setup", "owner"], ["/team", "Team", "owner"], ["/audit", "Audit log", "owner"], ["/data", "Data & privacy", "owner"]];

export function Layout() {
  const { signOut, me, can, switchTo } = useAuth();
  const holds = useLoad(() => api.holds("pending"), [], 10000);
  const pending = holds.data?.length ?? 0;
  const props = useLoad(() => api.inbox("pending"), [], 15000);
  const proposals = props.data?.length ?? 0;
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <header className="side">
        <div className="brand">SLMesh Guard</div>
        <nav className="nav" aria-label="Main">
          {links.filter(([, , min]) => !min || can(min)).map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              {label}
              {to === "/approvals" && pending > 0 && <span className="badge" aria-label={`${pending} pending`}>{pending}</span>}
              {to === "/inbox" && proposals > 0 && <span className="badge" aria-label={`${proposals} proposals`}>{proposals}</span>}
            </NavLink>
          ))}
        </nav>
        <div style={{ marginTop: "auto" }} className="stack">
          {me?.user && <p className="small" style={{ margin: 0 }}><b>{me.user.email}</b><br /><span className="muted">{me.role} in {me.workspace.name}</span></p>}
          {(me?.workspaces.length ?? 0) > 1 && (
            <label className="small">Workspace
              <select value={me!.workspace.id} onChange={(e) => void switchTo(e.target.value)}>{me!.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name} ({w.role})</option>)}</select>
            </label>
          )}
          <button className="small" onClick={signOut}>Sign out</button>
        </div>
      </header>
      <main id="main" className="main"><Outlet /></main>
    </div>
  );
}
