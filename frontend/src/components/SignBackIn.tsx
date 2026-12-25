import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";

/** The session ended while a page was open. The page stays as it was behind this, hidden, so nothing typed is lost. */
export function SignBackIn() {
  const t = useT();
  const { user, login, secondStep, endSession } = useAuth();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [ticket, setTicket] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => { box.current?.focus(); }, [ticket]);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const r = ticket ? await secondStep(ticket, code) : await login(user!.email, password);
      if ("ticket" in r) setTicket(r.ticket);
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <div role="dialog" aria-modal="true" aria-labelledby="back-in" className="fixed inset-0 z-[100] grid place-items-center overflow-y-auto bg-background p-4">
      <form className="w-full max-w-sm space-y-4" onSubmit={(e) => void submit(e)}>
        <h2 id="back-in" className="text-2xl font-semibold">{t("biTitle")}</h2>
        <p className="text-sm text-muted-foreground">{t("biHint")}</p>
        {ticket
          ? <div key="code" className="space-y-1"><Label htmlFor="bi-code">{t("biCode")}</Label><Input ref={box} id="bi-code" autoComplete="one-time-code" required minLength={6} maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} /></div>
          : <div key="password" className="space-y-1"><p className="text-sm font-medium">{user?.email}</p><Label htmlFor="bi-password">{t("biPassword")}</Label><Input ref={box} id="bi-password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></div>}
        {error != null && <ErrorMsg error={error} />}
        <Button className="w-full" disabled={busy}>{t("biGo")}</Button>
        <Button type="button" variant="ghost" className="w-full" onClick={endSession}>{t("biOther")}</Button>
        {user?.role === "client" && <p className="rounded-xl bg-primary-soft p-3 text-sm font-medium">{t("biCrisis")}</p>}
      </form>
    </div>
  );
}
