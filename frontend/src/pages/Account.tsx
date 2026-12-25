import { useState } from "react";
import { PageHeader } from "@/components/PageHeader";
import { LoginRedirect } from "@/components/LoginRedirect";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg, Loading } from "@/components/states";
import { api, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./client/common";
import { ReminderChoices } from "./ReminderChoices";
import { Security } from "./Security";

/** Shared busy, error and success state for the small forms below. */
function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [ok, setOk] = useState(false);
  async function run(fn: () => Promise<unknown>) {
    setBusy(true); setError(null); setOk(false);
    try { await fn(); setOk(true); return true; } catch (e) { setError(e); return false; } finally { setBusy(false); }
  }
  return { busy, error, ok, run };
}

function Details({ user }: { user: User }) {
  const t = useT();
  const { setUser } = useAuth();
  const [name, setName] = useState(user.name ?? "");
  const [language, setLanguage] = useState(user.language);
  const a = useAction();
  return (
    <Card><CardHeader><CardTitle>{t("accDetails")}</CardTitle></CardHeader><CardContent>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void a.run(async () => setUser(await api<User>("/auth/me", { method: "PATCH", json: { name, language } }))); }}>
        <p className="text-sm text-muted-foreground">{user.email}</p>
        <div className="space-y-1"><Label htmlFor="name">{t("accName")}</Label><Input id="name" autoComplete="name" required maxLength={150} value={name} onChange={(e) => setName(e.target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="language">{t("accLanguage")}</Label>
          <Select id="language" value={language} onChange={(e) => setLanguage(e.target.value)}><option value="en">English</option><option value="hi">हिन्दी</option></Select></div>
        {a.error != null && <ErrorMsg error={a.error} />}
        {a.ok && <p role="status" className="text-sm">{t("accSaved")}</p>}
        <Button disabled={a.busy || !name.trim()}>{t("save")}</Button>
      </form>
    </CardContent></Card>
  );
}

function Password({ first }: { first: boolean }) {
  const t = useT();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const a = useAction();
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (await a.run(() => api("/auth/password/change", { method: "POST", json: { current_password: current, new_password: next } }))) { setCurrent(""); setNext(""); if (first) window.location.reload(); }
  }
  return (
    <Card><CardHeader><CardTitle>{t(first ? "accFirstPassword" : "accPassword")}</CardTitle></CardHeader><CardContent>
      <form className="space-y-3" onSubmit={(e) => void submit(e)}>
        {first ? <p className="text-sm text-muted-foreground">{t("accFirstHint")}</p> : <div className="space-y-1"><Label htmlFor="current">{t("accCurrent")}</Label><Input id="current" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} /></div>}
        <div className="space-y-1"><Label htmlFor="next">{t("accNew")}</Label><Input id="next" type="password" autoComplete="new-password" minLength={8} maxLength={200} required value={next} onChange={(e) => setNext(e.target.value)} /></div>
        {a.error != null && <ErrorMsg error={a.error} />}
        {a.ok && <p role="status" className="text-sm">{t("accPasswordDone")}</p>}
        <Button disabled={a.busy}>{t(first ? "accFirstPassword" : "accPassword")}</Button>
      </form>
    </CardContent></Card>
  );
}

function Devices() {
  const t = useT();
  const { endSession } = useAuth();
  const a = useAction();
  return (
    <Card><CardHeader><CardTitle>{t("accDevices")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      <p className="text-muted-foreground">{t("accDevicesHint")}</p>
      {a.error != null && <ErrorMsg error={a.error} />}
      <Button variant="outline" disabled={a.busy} onClick={() => void a.run(() => api("/auth/logout-everywhere", { method: "POST" })).then((ok) => { if (ok) endSession(); })}>{t("accLogoutAll")}</Button>
    </CardContent></Card>
  );
}

function MyData() {
  const t = useT();
  return (
    <Card><CardHeader><CardTitle>{t("accData")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      <p className="text-muted-foreground">{t("accDataHint")}</p>
      <Button variant="outline" asChild><a href="/api/client/export" download="saarthi-my-data.json">{t("accDownload")}</a></Button>
    </CardContent></Card>
  );
}

type Deletion = Schemas["DeletionOut"];

function DeleteAccount({ role }: { role: string }) {
  const t = useT();
  const { data, reload } = useFetch<Deletion>("/account/deletion");
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const a = useAction();
  if (!data) return null;
  const years = Math.round((data.retention_days / 365) * 10) / 10;
  async function send(method: "POST" | "DELETE") {
    if (await a.run(() => api("/account/deletion", { method, ...(method === "POST" ? { json: { password } } : {}) }))) { setPassword(""); setOpen(false); reload(); }
  }
  return (
    <Card className={data.requested ? "border-destructive/50" : ""}><CardHeader><CardTitle>{t("delTitle")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      {data.requested ? <>
        <p role="status">{t("delPending")} <strong>{data.erase_after && new Date(data.erase_after).toLocaleDateString([], { dateStyle: "long" })}</strong>.</p>
        {a.error != null && <ErrorMsg error={a.error} />}
        <Button disabled={a.busy} onClick={() => void send("DELETE")}>{t("delKeep")}</Button>
      </> : !open ? <>
        <p className="text-muted-foreground">{t("delHint")}</p>
        <Button variant="outline" onClick={() => setOpen(true)}>{t("delStart")}</Button>
      </> : (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void send("POST"); }}>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            <li>{t("delGrace").replace("{n}", String(data.grace_days))}</li>
            {role === "client" && <li>{t("delSessions")}</li>}
            {role !== "practice_owner" && data.retention_days > 0 && <li>{t(role === "client" ? "delRecords" : "delRecordsTherapist").replace("{n}", String(years))}</li>}
          </ul>
          <div className="space-y-1"><Label htmlFor="delete-password">{t("accCurrent")}</Label>
            <Input id="delete-password" type="password" autoComplete="current-password" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} /></div>
          {a.error != null && <ErrorMsg error={a.error} />}
          <div className="flex flex-wrap gap-2"><Button disabled={a.busy}>{t("delConfirm")}</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>{t("cancelNo")}</Button></div>
        </form>
      )}
    </CardContent></Card>
  );
}

export default function Account() {
  const t = useT();
  const { user, loading } = useAuth();
  if (loading) return <Loading />;
  if (!user) return <LoginRedirect />;
  return (
    <div className="space-y-4">
      <PageHeader title={t("accTitle")} />
      {user.needs_two_step && <p role="alert" className="rounded-xl border border-amber-400 bg-amber-50 p-4 text-sm font-medium text-amber-900">Your practice asks everyone to use two-step login. Turn it on below to continue.</p>}
      <div className="grid items-start gap-4 md:grid-cols-2">
        <Details user={user} />{(user.role === "client" || user.role === "therapist") && <ReminderChoices client={user.role === "client"} />}<Security /><Password first={!user.has_password} /><Devices />
        {user.role === "client" && <MyData />}
        {user.role !== "admin" && <DeleteAccount role={user.role} />}
      </div>
    </div>
  );
}
