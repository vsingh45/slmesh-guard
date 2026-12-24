import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { Icon, type IconName } from "./Icons";
import { useLoad } from "../hooks";

type Link = readonly [to: string, label: string, icon: IconName, min?: "reviewer" | "owner"];
const groups: ReadonlyArray<readonly [string, ReadonlyArray<Link>]> = [
  ["Monitor", [["/", "Today", "home"], ["/overview", "Charts", "chart"], ["/trace", "Agent trace", "trace"], ["/ask", "Ask the guard", "chat"]]],
  ["Act", [["/approvals", "Approvals", "check"], ["/inbox", "Ops inbox", "inbox"], ["/redteam", "Attack my agent", "target"], ["/labels", "Labeling", "tag"]]],
  ["Manage", [["/policies", "Policies", "rules"], ["/model", "Model", "shield", "owner"], ["/setup", "Setup", "gear", "owner"], ["/team", "Team", "team", "owner"], ["/audit", "Audit log", "log", "owner"], ["/data", "Data & privacy", "lock", "owner"]]],
];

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
        <div className="brand"><Icon name="shield" size={22} />SLMesh Guard</div>
        <nav className="nav" aria-label="Main">
          {groups.map(([title, links]) => (
            <div className="nav-group" key={title}>
              <span className="nav-title" aria-hidden="true">{title}</span>
              {links.filter(([, , , min]) => !min || can(min)).map(([to, label, icon]) => (
                <NavLink key={to} to={to} end={to === "/"}>
                  <Icon name={icon} />
                  <span className="nav-label">{label}</span>
                  {to === "/approvals" && pending > 0 && <span className="badge" aria-label={`${pending} pending`}>{pending}</span>}
                  {to === "/inbox" && proposals > 0 && <span className="badge" aria-label={`${proposals} proposals`}>{proposals}</span>}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        <div className="side-foot stack">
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
