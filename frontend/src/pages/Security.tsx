import { useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { api, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./client/common";

type Info = Schemas["SecurityOut"];

function TwoStep({ s, reload }: { s: Info; reload: () => void }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<Schemas["TwoStepSetupOut"] | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const post = async <T,>(path: string, json: unknown) => { setError(null); try { return await api<T>(`/account/two-step/${path}`, { method: "POST", json }); } catch (e) { setError(e); return null; } };
  const field = (id: string, label: string, value: string, set: (v: string) => void, type = "text", complete = "one-time-code") => (
    <div className="space-y-1"><Label htmlFor={id}>{label}</Label><Input id={id} type={type} autoComplete={complete} required value={value} onChange={(e) => set(e.target.value)} /></div>);
  if (codes) return (
    <div className="space-y-3"><p role="status" className="font-medium">{t("tsOn")}</p><p>{t("tsRecovery")}</p>
      <ul className="grid grid-cols-2 gap-1 rounded-lg border p-3 font-mono" aria-label={t("tsCodes")}>{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      <Button onClick={() => { setCodes(null); reload(); }}>{t("tsSaved")}</Button></div>);
  if (s.two_step) return !open ? (
    <div className="space-y-3"><p>{t("tsIsOn").replace("{n}", String(s.recovery_left))}</p><Button variant="outline" onClick={() => setOpen(true)}>{t("tsStop")}</Button></div>) : (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void post("stop", { password, code }).then((r) => { if (r) { setOpen(false); setPassword(""); setCode(""); reload(); } }); }}>
      {field("ts-pass", t("accCurrent"), password, setPassword, "password", "current-password")}{field("ts-code", t("tsCode"), code, setCode)}
      {error != null && <ErrorMsg error={error} />}<Button>{t("tsStop")}</Button></form>);
  if (setup) return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void post<Schemas["RecoveryOut"]>("confirm", { code }).then((r) => { if (r) { setCodes(r.codes); setSetup(null); setOpen(false); setPassword(""); setCode(""); } }); }}>
      <p>{t("tsScan")}</p><div className="w-fit rounded-lg border bg-white p-3"><QRCodeSVG value={setup.link} size={168} title={t("tsScan")} /></div>
      <p className="break-all text-muted-foreground">{t("tsKey")}: <span className="font-mono">{setup.secret}</span></p>
      {field("ts-code", t("tsCode"), code, setCode)}{error != null && <ErrorMsg error={error} />}<Button>{t("tsConfirm")}</Button></form>);
  return (
    <div className="space-y-3"><p className="text-muted-foreground">{t("tsHint")}</p>
      {!s.has_password ? <p>{t("tsNeedPassword")}</p> : !open ? <Button variant="outline" onClick={() => setOpen(true)}>{t("tsStart")}</Button> : (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void post<Schemas["TwoStepSetupOut"]>("start", { password }).then((r) => r && setSetup(r)); }}>
          {field("ts-pass", t("accCurrent"), password, setPassword, "password", "current-password")}{error != null && <ErrorMsg error={error} />}<Button>{t("tsNext")}</Button></form>)}
    </div>);
}

export function Security() {
  const t = useT();
  const [params] = useSearchParams();
  const { data: s, reload: again } = useFetch<Info>("/account/security");
  const { setUser } = useAuth();
  const reload = () => { again(); void api<User>("/auth/me").then(setUser).catch(() => undefined); };  // it may be what the practice was waiting for
  const [sent, setSent] = useState("");
  const [error, setError] = useState<unknown>(null);
  if (!s) return null;
  return (
    <Card><CardHeader><CardTitle>{t("secTitle")}</CardTitle></CardHeader><CardContent className="space-y-5 text-sm">
      {!s.email_verified && s.can_send_link && <div className="space-y-2"><p>{t("secEmail")}</p>
        {sent ? <p role="status">{t("secEmailSent")}</p> : <Button variant="outline" onClick={() => { setError(null); api<{ message: string }>("/account/email/send-link", { method: "POST" }).then((r) => setSent(r.message)).catch(setError); }}>{t("secEmailSend")}</Button>}</div>}
      <div className="space-y-2"><h3 className="font-medium">{t("tsTitle")}</h3><TwoStep s={s} reload={reload} /></div>
      {(s.google_available || s.google_connected) && <div className="space-y-2"><h3 className="font-medium">Google</h3>
        {params.get("google") === "taken" && <p role="alert">{t("gTaken")}</p>}
        {s.google_connected ? <><p>{t("gOn")}</p><Button variant="outline" onClick={() => { setError(null); api("/account/google", { method: "DELETE" }).then(reload).catch(setError); }}>{t("gStop")}</Button></>
          : <Button variant="outline" asChild><a href="/api/auth/google/start?connect=true">{t("gStart")}</a></Button>}</div>}
      {error != null && <ErrorMsg error={error} />}
    </CardContent></Card>
  );
}
