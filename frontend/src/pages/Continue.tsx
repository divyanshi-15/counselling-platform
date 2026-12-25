import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ErrorMsg, Loading } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fragmentToken } from "@/lib/invite";
import { STRINGS, type Key } from "@/lib/i18n";
import type { Schemas } from "./client/common";

/** A therapist's existing client opens their invitation. The page is bilingual before there is an account to hold a language. */
export default function Continue() {
  const { user, loading, setUser } = useAuth();
  const nav = useNavigate();
  const [lang, setLang] = useState<"en" | "hi">("en");
  const t = (k: Key) => STRINGS[lang][k];
  const [token] = useState(() => fragmentToken("continue"));
  const [data, setData] = useState<Schemas["ClientInvitePreview"] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  useEffect(() => {
    if (token) api<Schemas["ClientInvitePreview"]>("/client-invites/preview", { method: "POST", json: { token } }).then((d) => { setData(d); setName(d.name); }).catch(setError);
  }, [token]);

  async function accept(e?: React.FormEvent) {
    e?.preventDefault(); setBusy(true); setFailed(null);
    try {
      const r = await api<{ user: User }>("/client-invites/accept", { method: "POST", json: { token, ...(data?.has_account ? {} : { name, password, language: lang }) } });
      sessionStorage.removeItem("token:continue"); setUser(r.user); nav(`/client/book/${data!.therapist_id}`);
    } catch (err) { setFailed(err); setBusy(false); }
  }

  if (loading || (token && !data && error == null)) return <Loading />;
  const mine = user && data && user.email === data.email;
  return (
    <div className="mx-auto max-w-md space-y-3">
      <div className="flex justify-end gap-1" role="group" aria-label="Language / भाषा">{([["en", "English"], ["hi", "हिन्दी"]] as const).map(([k, label]) => <Button key={k} variant={lang === k ? "default" : "ghost"} aria-pressed={lang === k} onClick={() => setLang(k)}>{label}</Button>)}</div>
      <Card><CardHeader><CardTitle className="text-xl">{data ? t("ctTitle").replace("{name}", data.therapist) : t("ctInvite")}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
        {!token ? <p>{t("ctNoLink")}</p> : error != null ? <ErrorMsg error={error} /> : data && <>
          <p>{t("ctAbout").replace("{practice}", data.practice)}</p>
          {data.sessions_paid > 0 && <p className="rounded-xl bg-primary-soft p-3 font-medium">{t("ctPaid").replace("{n}", String(data.sessions_paid))}</p>}
          <p className="text-muted-foreground">{t("ctSee")}</p>
          {failed != null && <ErrorMsg error={failed} />}
          {data.has_account ? (mine ? <Button disabled={busy} onClick={() => void accept()}>{t("ctAccept")}</Button>
            : <div className="space-y-2"><p>{t("ctLogin").replace("{email}", data.email)}</p><Button asChild><Link to="/login?next=/continue">{t("ctLoginButton")}</Link></Button></div>)
            : <form className="space-y-3" onSubmit={(e) => void accept(e)}>
              <div className="space-y-1"><Label htmlFor="c-email">{t("ctEmail")}</Label><Input id="c-email" value={data.email} readOnly autoComplete="username" /></div>
              <div className="space-y-1"><Label htmlFor="c-name">{t("ctName")}</Label><Input id="c-name" required maxLength={150} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} /></div>
              <div className="space-y-1"><Label htmlFor="c-pass">{t("ctPassword")}</Label><Input id="c-pass" type="password" required minLength={8} maxLength={200} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></div>
              <Button className="w-full" disabled={busy}>{t("ctCreate")}</Button></form>}
          <Button variant="ghost" disabled={busy} onClick={() => void api("/client-invites/decline", { method: "POST", json: { token } }).then(() => setError(new Error(t("ctDeclined")))).catch(setFailed)}>{t("ctDecline")}</Button>
        </>}
        <p className="border-t pt-3 text-muted-foreground">{t("ctCrisis")}</p>
      </CardContent></Card>
    </div>
  );
}
