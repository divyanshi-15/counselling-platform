import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ErrorMsg, Loading } from "@/components/states";
import { PageHeader } from "@/components/PageHeader";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { fragmentToken } from "@/lib/invite";
import { useFetch } from "@/lib/useFetch";
import { monthRange } from "@/lib/utils";
import type { Schemas } from "./client/common";

const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString([], { dateStyle: "medium" });

function Offer({ code }: { code: string }) {
  const t = useT();
  const { user } = useAuth();
  const nav = useNavigate();
  const { data, error } = useFetch<Schemas["ProgrammePreview"]>(`/programmes/${encodeURIComponent(code)}`);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <><ErrorMsg error={error} /><Button variant="outline" asChild><Link to="/join">{t("coOther")}</Link></Button></>;
  if (!data) return <Loading />;
  async function join() {
    setBusy(true); setFailed(null);
    try { await api(`/programmes/${encodeURIComponent(code)}/join`, { method: "POST" }); nav(`/p/${data!.practice_slug}`); } catch (e) { setFailed(e); setBusy(false); }
  }
  return (<>
    <p className="text-lg font-semibold">{t("coOffer").replace("{company}", data.company).replace("{n}", String(data.sessions_each)).replace("{practice}", data.practice)}</p>
    <p>{t("coUntil").replace("{day}", day(data.ends_on))}</p>
    <div className="rounded-xl bg-primary-soft p-3"><p className="font-medium">{t("coPrivate")}</p><p>{t("coPrivateMore")}</p></div>
    {failed != null && <ErrorMsg error={failed} />}
    {user?.role === "client" ? <Button disabled={busy} onClick={() => void join()}>{t("coJoin")}</Button>
      : user ? <p>{t("coClientOnly")}</p>
        : <div className="flex flex-wrap gap-2"><Button asChild><Link to={`/signup?role=client&next=/join/${code}`}>{t("coSignup")}</Link></Button><Button variant="outline" asChild><Link to={`/login?next=/join/${code}`}>{t("ctLoginButton")}</Link></Button></div>}
    <p className="text-muted-foreground">{t("ctCrisis")}</p></>);
}

export function JoinProgramme() {
  const t = useT();
  const { code } = useParams();
  const nav = useNavigate();
  const [typed, setTyped] = useState("");
  return (
    <div className="mx-auto max-w-lg"><Card><CardHeader><CardTitle className="text-xl">{t("coTitle")}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {code ? <Offer code={code} /> : <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); nav(`/join/${typed.replace(/[^A-Za-z0-9]/g, "")}`); }}>
        <div className="space-y-1"><Label htmlFor="code">{t("coCode")}</Label><Input id="code" required minLength={6} maxLength={20} autoCapitalize="characters" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} /></div><Button>{t("coLook")}</Button></form>}
    </CardContent></Card></div>
  );
}

/** For the company's HR team, opened from a private link. Grouped numbers only. */
export function CompanyReport() {
  const [token] = useState(() => fragmentToken("company-report"));
  const [data, setData] = useState<Schemas["CompanyReportOut"] | null>(null);
  const [error, setError] = useState<unknown>(token ? null : new Error("This page needs the link the practice sent you."));
  useEffect(() => { if (token) api<Schemas["CompanyReportOut"]>("/company-report", { method: "POST", json: { token } }).then(setData).catch(setError); }, [token]);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const hidden = data.joined_at_least == null;
  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <PageHeader title={data.company} subtitle={`Counselling programme with ${data.practice}, ${day(data.starts_on)} to ${day(data.ends_on)}`} action={<Button className="print:hidden" variant="outline" onClick={() => window.print()}>Print</Button>} />
      {hidden ? <p className="rounded-2xl border bg-card p-6">Fewer than five people have joined so far. Numbers appear once at least five have, so nobody can be picked out.</p> : <>
        <dl className="grid gap-3 sm:grid-cols-2">{[["Staff who joined", `${data.joined_at_least} or more, of ${data.people} places`], ["Sessions held", data.sessions]].map(([k, v]) => <div key={k} className="rounded-2xl border bg-card p-4"><dt className="text-sm text-muted-foreground">{k}</dt><dd className="text-xl font-semibold">{v}</dd></div>)}</dl>
        {data.months.length > 0 && <table className="w-full text-left text-sm"><thead><tr className="text-muted-foreground"><th className="py-2">Month</th><th>Sessions held</th></tr></thead><tbody>{data.months.map((m) => <tr key={m.month} className="border-t"><td className="py-2">{monthRange(m.first_month, m.month)}</td><td>{m.sessions ?? "Hidden: fewer than five people"}</td></tr>)}</tbody></table>}</>}
      <p className="text-sm text-muted-foreground">Months with fewer than five people are counted together with the next ones, so the total can be lower than the number of sessions held. Names, topics, scores and notes are never shared with an employer.</p>
    </div>
  );
}
