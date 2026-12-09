import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLoad } from "../hooks";

const links = [["/", "Overview"], ["/trace", "Agent trace"], ["/approvals", "Approvals"], ["/inbox", "Ops inbox"], ["/redteam", "Attack my agent"], ["/ask", "Ask the guard"], ["/labels", "Labeling"], ["/policies", "Policies"], ["/setup", "Setup"]] as const;

export function Layout() {
  const { signOut } = useAuth();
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
          {links.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              {label}
              {to === "/approvals" && pending > 0 && <span className="badge" aria-label={`${pending} pending`}>{pending}</span>}
              {to === "/inbox" && proposals > 0 && <span className="badge" aria-label={`${proposals} proposals`}>{proposals}</span>}
            </NavLink>
          ))}
        </nav>
        <button className="small" onClick={signOut} style={{ marginTop: "auto" }}>Sign out</button>
      </header>
      <main id="main" className="main"><Outlet /></main>
    </div>
  );
}
