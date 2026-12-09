import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, getKey, setKey, setUnauthorizedHandler } from "./api";
import type { Me, Role } from "./types";

const RANK: Record<Role, number> = { agent: 0, viewer: 1, reviewer: 2, owner: 3 };
interface Auth {
  signedIn: boolean; ready: boolean; me: Me | null; role: Role;
  signIn: (email: string, password: string, workspace?: string) => Promise<void>;
  switchTo: (workspace: string) => Promise<void>; signOut: () => void;
  can: (minimum: Role) => boolean;
}
// Without a provider (component tests) the user is an owner, so pages render all their controls.
const Ctx = createContext<Auth>({ signedIn: true, ready: true, me: null, role: "owner", signIn: async () => {}, switchTo: async () => {}, signOut: () => {}, can: () => true });
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const signOut = () => { void api.logout().catch(() => {}); setKey(null); setMe(null); };
  useEffect(() => {
    setUnauthorizedHandler(() => { setKey(null); setMe(null); });
    // A reload keeps you signed in: the session lives in an HttpOnly cookie, not in page memory.
    api.me().then((m) => setMe(m)).catch(() => {}).finally(() => setReady(true));
  }, []);
  const signIn = async (email: string, password: string, workspace?: string) => {
    await api.login(email, password, workspace);
    setMe(await api.me());
  };
  const switchTo = async (workspace: string) => { await api.switchWorkspace(workspace); setMe(await api.me()); };
  const role = me?.role ?? "viewer";
  return <Ctx.Provider value={{ signedIn: !!me || !!getKey(), ready, me, role, signIn, switchTo, signOut, can: (m) => RANK[role] >= RANK[m] }}>{children}</Ctx.Provider>;
}
