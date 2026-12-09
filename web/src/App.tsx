import { Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { Audit } from "./pages/Audit";
import { DataPrivacy } from "./pages/DataPrivacy";
import { Team } from "./pages/Team";
import { Layout } from "./components/Layout";
import { Approvals } from "./pages/Approvals";
import { Ask } from "./pages/Ask";
import { Inbox } from "./pages/Inbox";
import { RedTeam } from "./pages/RedTeam";
import { Labels } from "./pages/Labels";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Runs } from "./pages/Runs";
import { Today } from "./pages/Today";
import { Policies } from "./pages/Policies";
import { Setup } from "./pages/Setup";
import { Trace } from "./pages/Trace";

export function App() {
  const { signedIn, ready } = useAuth();
  if (!ready) return <main className="main"><p role="status" className="muted">Loading…</p></main>;
  if (!signedIn) return <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Today />} />
        <Route path="overview" element={<Overview />} />
        <Route path="runs" element={<Runs />} />
        <Route path="runs/:runId" element={<Runs />} />
        <Route path="trace" element={<Trace />} />
        <Route path="trace/:requestId" element={<Trace />} />
        <Route path="approvals" element={<Approvals />} />
        <Route path="inbox" element={<Inbox />} />
        <Route path="redteam" element={<RedTeam />} />
        <Route path="ask" element={<Ask />} />
        <Route path="labels" element={<Labels />} />
        <Route path="policies" element={<Policies />} />
        <Route path="setup" element={<Setup />} />
        <Route path="team" element={<Team />} />
        <Route path="audit" element={<Audit />} />
        <Route path="data" element={<DataPrivacy />} />
        <Route path="*" element={<Today />} />
      </Route>
    </Routes>
  );
}
