import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, SIGNED_OUT, type User } from "./api";
import { stopPush } from "./push";

interface AuthState {
  user: User | null; loading: boolean;
  /** A ticket instead of a user means the person must still enter a code from their authenticator app. */
  login: (email: string, password: string) => Promise<User | { ticket: string }>;
  secondStep: (ticket: string, code: string) => Promise<User>;
  logout: () => Promise<void>;
  /** The server already ended the session; forget it here too. */
  endSession: () => void;
  setUser: (user: User) => void;
  signedOut: "no" | "expired" | "chosen";
}

const Ctx = createContext<AuthState | null>(null);
export const useAuth = () => {
  const v = useContext(Ctx);
  if (!v) throw new Error("AuthProvider missing");
  return v;
};

export const homeFor = (role: string) =>
  ({ client: "/client", therapist: "/therapist", practice_owner: "/owner", admin: "/admin" })[role] ?? "/";

/** Therapists whose credentials are still open land on the profile page; everyone else on their usual home. */
export async function landingFor(role: string): Promise<string> {
  if (role === "therapist") {
    try {
      const p = await api<{ verification_status: string }>("/therapists/me/profile");
      if (p.verification_status === "draft" || p.verification_status === "changes_requested") return "/therapist/profile";
    } catch { /* fall back to the dashboard */ }
  }
  return homeFor(role);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [signedOut, setSignedOut] = useState<AuthState["signedOut"]>("no");

  useEffect(() => {
    api<User>("/auth/me")
      .then(setUser)
      .catch((e) => { if (!(e instanceof ApiError && e.status === 401)) console.error(e); })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    const expired = () => setUser((u) => { if (u) setSignedOut("expired"); return null; });
    window.addEventListener(SIGNED_OUT, expired);
    return () => window.removeEventListener(SIGNED_OUT, expired);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const r = await api<{ user: User | null; ticket?: string }>("/auth/login", { method: "POST", json: { email, password } });
    if (!r.user) return { ticket: r.ticket! };
    const me = await api<User>("/auth/me");  // also says whether the practice still waits for two-step login
    setSignedOut("no");
    setUser(me);
    return me;
  }, []);
  const secondStep = useCallback(async (ticket: string, code: string) => {
    const r = await api<{ user: User }>("/auth/login/second-step", { method: "POST", json: { ticket, code } });
    setSignedOut("no");
    setUser(r.user);
    return r.user;
  }, []);
  const endSession = useCallback(() => { setSignedOut("chosen"); setUser(null); }, []);
  const logout = useCallback(async () => {
    await stopPush().catch(() => undefined);
    await api("/auth/logout", { method: "POST" });
    endSession();
  }, [endSession]);

  return <Ctx.Provider value={{ user, loading, login, secondStep, logout, endSession, setUser, signedOut }}>{children}</Ctx.Provider>;
}
