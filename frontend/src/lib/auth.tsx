import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, SIGNED_IN, SIGNED_OUT, type User } from "./api";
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
  ({ client: "/client", therapist: "/therapist", practice_owner: "/owner", admin: "/admin", front_desk: "/desk" })[role] ?? "/";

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
    let timer = 0;
    const waits = [1000, 3000, 6000];  // an update of the site takes a few seconds: that is no reason to look signed out
    const ask = () => void api<User>("/auth/me").then((u) => { setUser(u); setLoading(false); }).catch((e) => {
      const wait = e instanceof ApiError && e.status === 401 ? undefined : waits.shift();
      if (wait) timer = window.setTimeout(ask, wait); else setLoading(false);
    });
    ask();
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    const expired = () => setSignedOut((s) => (s === "chosen" ? s : "expired"));  // the person stays known, and SignBackIn asks for the password
    window.addEventListener(SIGNED_OUT, expired);
    return () => window.removeEventListener(SIGNED_OUT, expired);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const r = await api<{ user: User | null; ticket?: string }>("/auth/login", { method: "POST", json: { email, password } });
    if (!r.user) return { ticket: r.ticket! };
    const me = await api<User>("/auth/me");  // also says whether the practice still waits for two-step login
    setSignedOut("no");
    setUser(me);
    window.dispatchEvent(new Event(SIGNED_IN));
    return me;
  }, []);
  const secondStep = useCallback(async (ticket: string, code: string) => {
    const r = await api<{ user: User }>("/auth/login/second-step", { method: "POST", json: { ticket, code } });
    setSignedOut("no");
    setUser(r.user);
    window.dispatchEvent(new Event(SIGNED_IN));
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
