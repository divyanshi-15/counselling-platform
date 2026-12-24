import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { homeFor, useAuth } from "@/lib/auth";
import { useFetch } from "@/lib/useFetch";

type Message = { message: string };

export function ForgotPassword() {
  const config = useFetch<{ password_reset: boolean }>("/config");
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setSent((await api<Message>("/auth/password/forgot", { method: "POST", json: { email } })).message); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }

  if (config.loading) return <Loading />;
  return (
    <div className="mx-auto max-w-sm space-y-6">
      <h1 className="text-2xl font-semibold">Reset your password</h1>
      {!config.data?.password_reset
        ? <p>Password reset by email is not available here yet. Please <Link className="text-primary underline" to="/contact">contact us</Link>.</p>
        : sent ? <p role="status">{sent}</p> : (
          <form className="space-y-3" onSubmit={(e) => void submit(e)}>
            <div className="space-y-1"><Label htmlFor="email">Email</Label><Input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></div>
            {error != null && <ErrorMsg error={error} />}
            <Button className="w-full" disabled={busy}>{busy ? "Sending…" : "Send reset link"}</Button>
          </form>
        )}
      <p className="text-sm"><Link className="text-primary underline" to="/login">Back to log in</Link></p>
    </div>
  );
}

export function ResetPassword() {
  // The token arrives in the URL fragment, which browsers never send to a server; drop it from the address bar too.
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  useEffect(() => { window.history.replaceState(null, "", window.location.pathname); }, []);
  const [password, setPassword] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setDone((await api<Message>("/auth/password/reset", { method: "POST", json: { token, new_password: password } })).message); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-sm space-y-6">
      <h1 className="text-2xl font-semibold">Choose a new password</h1>
      {done ? <><p role="status">{done}</p><Button asChild><Link to="/login">Log in</Link></Button></>
        : !token ? <p>This link is incomplete. <Link className="text-primary underline" to="/forgot-password">Ask for a new one</Link>.</p> : (
          <form className="space-y-3" onSubmit={(e) => void submit(e)}>
            <div className="space-y-1"><Label htmlFor="new-password">New password (8+ characters)</Label>
              <Input id="new-password" type="password" autoComplete="new-password" minLength={8} maxLength={200} required value={password} onChange={(e) => setPassword(e.target.value)} /></div>
            {error != null && <><ErrorMsg error={error} /><p className="text-sm"><Link className="text-primary underline" to="/forgot-password">Ask for a new link</Link></p></>}
            <Button className="w-full" disabled={busy}>{busy ? "Saving…" : "Save new password"}</Button>
          </form>
        )}
    </div>
  );
}

export function VerifyEmail() {
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  const { user, setUser } = useAuth();
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { window.history.replaceState(null, "", window.location.pathname); }, []);
  async function confirm() {
    setError(null);
    try { setDone((await api<Message>("/auth/email/verify", { method: "POST", json: { token } })).message); if (user) setUser({ ...user, email_verified: true }); } catch (e) { setError(e); }
  }
  // A button, not an automatic request: mail scanners open links, and this one works once.
  return (
    <div className="mx-auto max-w-sm space-y-6">
      <h1 className="text-2xl font-semibold">Confirm your email</h1>
      {done ? <><p role="status">{done}</p><Button asChild><Link to={user ? homeFor(user.role) : "/login"}>Continue</Link></Button></>
        : !token ? <p>This link is incomplete. You can ask for a new one on your <Link className="text-primary underline" to="/account">account page</Link>.</p>
          : <>{error != null && <ErrorMsg error={error} />}<Button className="w-full" onClick={() => void confirm()}>Confirm my email</Button></>}
    </div>
  );
}
