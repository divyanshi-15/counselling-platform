import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useLang, useT, type Key } from "@/lib/i18n";
import { currentPush, pushSupported, startPush, stopPush } from "@/lib/push";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./client/common";

type Reach = Schemas["ReachOut"];

/** How this person hears about sessions: email, text, WhatsApp, and notifications in this browser. */
export function ReminderChoices({ client }: { client: boolean }) {
  const t = useT();
  const lang = useLang();
  const start = useFetch<Reach>("/account/reminders");
  const [r, setR] = useState<Reach | null>(null);
  const [here, setHere] = useState(false);
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (start.data) setR(start.data); }, [start.data]);
  useEffect(() => { void currentPush().then((s) => setHere(!!s)).catch(() => undefined); }, []);
  if (!r) return null;
  const canPush = !!r.push_key && pushSupported();
  if (!client && !canPush) return null;
  const run = (p: Promise<unknown>) => { setError(null); setNote(""); return p.catch(setError); };
  const call = (path: string, method: string, json?: unknown) => run(api<Reach>(path, { method, json }).then(setR));
  const choose = (k: "session_email" | "session_sms" | "session_whatsapp", on: boolean) =>
    call("/account/reminders", "PUT", { session_email: r.session_email, session_sms: r.session_sms, session_whatsapp: r.session_whatsapp, [k]: on });
  const box = (k: "session_email" | "session_sms" | "session_whatsapp", label: Key, off = false) => (
    <label className="flex items-center gap-2"><input type="checkbox" checked={r[k]} disabled={off} onChange={(e) => void choose(k, e.target.checked)} />{t(label)}</label>);
  const texts = r.sms_available || r.whatsapp_available;
  return (
    <Card><CardHeader><CardTitle>{t("reTitle")}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {client && <div className="space-y-2"><p className="text-muted-foreground">{t("reHint")}</p>
        {box("session_email", "reEmail")}
        {r.sms_available && box("session_sms", "reSms", !r.phone_confirmed)}
        {r.whatsapp_available && box("session_whatsapp", "reWhatsapp", !r.phone_confirmed)}</div>}
      {client && texts && (r.phone_confirmed ? (
        <p className="flex flex-wrap items-center gap-2">{t("rePhoneIs").replace("{n}", r.phone_ending ?? "")}<Button variant="ghost" onClick={() => void call("/account/phone", "DELETE")}>{t("rePhoneRemove")}</Button></p>
      ) : waiting ? (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void run(api<Reach>("/account/phone/confirm", { method: "POST", json: { code } }).then((d) => { setR(d); setWaiting(false); setCode(""); })); }}>
          <div className="space-y-1"><Label htmlFor="ph-code">{t("reCode")}</Label><Input id="ph-code" inputMode="numeric" autoComplete="one-time-code" required pattern="\d{6}" value={code} onChange={(e) => setCode(e.target.value)} /></div>
          <Button>{t("reConfirm")}</Button><Button type="button" variant="ghost" onClick={() => setWaiting(false)}>{t("back2")}</Button></form>
      ) : (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void run(api("/account/phone", { method: "POST", json: { phone } }).then(() => setWaiting(true))); }}>
          <div className="space-y-1"><Label htmlFor="ph">{t("rePhone")}</Label><Input id="ph" type="tel" autoComplete="tel-national" required value={phone} onChange={(e) => setPhone(e.target.value)} /></div>
          <Button variant="outline">{t("reSendCode")}</Button></form>
      ))}
      {canPush && <div className="space-y-2"><p className="text-muted-foreground">{t("rePushHint")}</p>
        {here ? <Button variant="outline" onClick={() => void run(stopPush().then(() => setHere(false)))}>{t("rePushOff")}</Button>
          : <Button variant="outline" onClick={() => void run(startPush(r.push_key!, lang).then((ok) => { setHere(ok); if (!ok) setNote(t("rePushNo")); }))}>{t("rePushOn")}</Button>}
        {note && <p role="status">{note}</p>}</div>}
      {error != null && <ErrorMsg error={error} />}
    </CardContent></Card>
  );
}
