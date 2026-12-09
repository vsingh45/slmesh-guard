import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, setKey, setUnauthorizedHandler } from "./api";

interface Auth { signedIn: boolean; signIn: (key: string) => Promise<void>; signOut: () => void; key: string | null }
const Ctx = createContext<Auth>(null as unknown as Auth);
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [key, setK] = useState<string | null>(null);
  const signOut = () => { setKey(null); setK(null); };
  useEffect(() => { setUnauthorizedHandler(signOut); }, []);
  const signIn = async (k: string) => {
    setKey(k.trim());
    try { await api.stats("24h"); setK(k.trim()); } catch (e) { setKey(null); throw e; }
  };
  return <Ctx.Provider value={{ signedIn: !!key, signIn, signOut, key }}>{children}</Ctx.Provider>;
}
