import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { GoogleButton } from "@/components/GoogleButton";
import { ErrorMsg } from "@/components/states";
import { homeFor, landingFor, useAuth } from "@/lib/auth";
import { pendingInvite } from "@/lib/invite";

const GOOGLE: Record<string, string> = {
  failed: "Google sign-in did not finish. Please try again.",
  exists: "There is already an account with this email. Log in with its password, then connect Google on your account page.",
};

export default function Login() {
  const { login, secondStep, user } = useAuth();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const next = params.get("next");
  const google = params.get("google") ?? "";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [ticket, setTicket] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("second-step") ?? "");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (window.location.hash) window.history.replaceState(null, "", window.location.pathname); }, []);

  const enter = useCallback(async (role: string) => {
    const home = homeFor(role);
    nav(role === "therapist" && pendingInvite() ? "/invitation" : next && (next === home || next.startsWith(`${home}/`) || next === "/account" || (role === "client" && /^\/(continue|join|match)(\/|$)/.test(next))) ? next : await landingFor(role), { replace: true });
  }, [nav, next]);
  useEffect(() => { if (google === "done" && user) void enter(user.role); }, [google, user, enter]);

  async function run(fn: () => Promise<{ role: string } | { ticket: string }>) {
    setBusy(true); setError(null);
    try { const r = await fn(); if ("ticket" in r) setTicket(r.ticket); else await enter(r.role); } catch (e) { setError(e); } finally { setBusy(false); }
  }

  if (ticket) return (
    <div className="mx-auto max-w-sm space-y-6">
      <h1 className="text-2xl font-semibold">Enter your code</h1>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void run(() => secondStep(ticket, code)); }}>
        <div className="space-y-1"><Label htmlFor="code">Code from your authenticator app</Label>
          <Input id="code" autoFocus autoComplete="one-time-code" required minLength={6} maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} /></div>
        <p className="text-sm text-muted-foreground">No phone with you? Enter one of your recovery codes.</p>
        {error != null && <ErrorMsg error={error} />}
        <Button className="w-full" disabled={busy}>Log in</Button>
      </form>
      <Button variant="ghost" onClick={() => { setTicket(""); setCode(""); setError(null); }}>Start again</Button>
    </div>
  );
  return (
    <div className="mx-auto max-w-sm space-y-6">
      <h1 className="text-2xl font-semibold">Log in</h1>
      {params.has("expired") && <p role="status" className="rounded-xl border bg-primary-soft p-3 text-sm">You were signed out after a while without activity. Log in to carry on.</p>}
      {GOOGLE[google] && <p role="alert" className="rounded-xl border bg-primary-soft p-3 text-sm">{GOOGLE[google]}</p>}
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void run(() => login(email, password)); }}>
        <div className="space-y-1"><Label htmlFor="email">Email</Label><Input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="password">Password</Label><Input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></div>
        {error != null && <ErrorMsg error={error} />}
        <Button className="w-full" disabled={busy}>Log in</Button>
      </form>
      <GoogleButton />
      <p className="text-sm"><Link className="text-primary underline" to="/forgot-password">Forgot your password?</Link></p>
      <p className="text-sm">No account? <Link className="text-primary underline" to="/signup">Sign up</Link></p>
    </div>
  );
}
