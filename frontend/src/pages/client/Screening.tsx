import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { dayText } from "@/lib/utils";
import { useFetch } from "@/lib/useFetch";
import { CrisisBox, fmt, RequireClient, type Schemas } from "./common";

type Test = Schemas["InstrumentOut"];
const day = (iso: string) => dayText(iso, document.documentElement.lang);

function Scores({ r }: { r: Schemas["ScreeningResult"] }) {
  return <span className="font-medium">{r.scales.map((s) => `${r.scales.length > 1 ? `${s.name} ` : ""}${s.score}/${s.max}`).join(" · ")}</span>;
}

function List() {
  const t = useT();
  const mine = useFetch<Schemas["ScreeningsOut"]>("/client/screenings");
  const tests = useFetch<Schemas["InstrumentsOut"]>("/screening/instruments");
  if (mine.loading || tests.loading) return <Loading />;
  if (mine.error != null || !mine.data || !tests.data) return <ErrorMsg error={mine.error ?? tests.error} />;
  return (
    <div className="space-y-6">
      <PageHeader title={t("scrTitle")} />
      <p className="text-sm text-muted-foreground">{t("scrIntro")}</p>
      {mine.data.open.length > 0 && <section className="space-y-3"><h2 className="text-lg font-semibold">{t("scrAsked")}</h2>
        {mine.data.open.map((r) => (
          <Card key={r.id} className="border-primary/50"><CardContent className="flex flex-wrap items-center justify-between gap-2 pt-4">
            <div><p className="font-medium">{r.name}</p><p className="text-sm text-muted-foreground">{r.about}{r.due_on ? ` · ${t("dueBy")} ${day(r.due_on)}` : ""}</p></div>
            <Button asChild><Link to={`/client/screening/${r.type}`}>{t("scrStart")}</Link></Button></CardContent></Card>
        ))}</section>}
      <section className="space-y-3"><h2 className="text-lg font-semibold">{t("scrOwn")}</h2>
        <div className="grid gap-3 sm:grid-cols-2">{tests.data.items.map((x) => (
          <Card key={x.type}><CardContent className="space-y-2 pt-4"><p className="font-medium">{x.name}</p><p className="text-sm text-muted-foreground">{x.about}</p>
            <Button variant="outline" asChild><Link to={`/client/screening/${x.type}`} aria-label={`${t("scrStart")} ${x.name}`}>{t("scrStart")}</Link></Button></CardContent></Card>
        ))}</div></section>
      <section className="space-y-2"><h2 className="text-lg font-semibold">{t("scrResults")}</h2>
        <p className="text-sm text-muted-foreground">{t("scrNotDiagnosis")}</p>
        {mine.data.results.length === 0 ? <Empty>{t("scrNoResults")}</Empty> : (
          <ul className="space-y-1 text-sm">{mine.data.results.map((r) => <li key={r.id} className="flex flex-wrap justify-between gap-2 rounded border bg-card p-3"><span>{r.name} · {fmt(r.taken_at)}</span><Scores r={r} /></li>)}</ul>)}
      </section>
    </div>
  );
}

function Questions({ test }: { test: Test }) {
  const t = useT();
  const { user } = useAuth();
  const [answers, setAnswers] = useState<(number | null)[]>(() => test.items.map(() => null));
  const [i, setI] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<Schemas["SubmittedOut"] | null>(null);
  useEffect(() => { document.getElementById("question")?.focus(); }, [i]);
  if (done?.status === "crisis") return <CrisisBox message={done.message ?? ""} />; // nothing else shown
  if (done?.result) return (
    <div className="space-y-3"><PageHeader title={t("scrDone")} />
      <p className="text-lg"><Scores r={done.result} /></p><p>{t("scrNotDiagnosis")}</p>
      <Button asChild><Link to="/client/screening">{t("back")}</Link></Button></div>
  );
  const last = i === test.items.length - 1;
  async function send() {
    setBusy(true); setError(null);
    try { setDone(await api<Schemas["SubmittedOut"]>("/client/screenings", { method: "POST", json: { type: test.type, answers, language: test.language } })); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-4">
      <PageHeader title={test.name} />
      <p className="text-sm text-muted-foreground">{t(user?.language === "hi" && test.language !== "hi" ? "scrEnglish" : "scrChoose")}</p>
      <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={test.items.length} aria-valuenow={i + 1} aria-label={test.name}><div className="h-full bg-primary" style={{ width: `${((i + 1) / test.items.length) * 100}%` }} /></div>
      <Card><CardHeader><p className="text-sm text-muted-foreground">{test.question}</p>
        <CardTitle><span id="question" tabIndex={-1} className="outline-none">{i + 1}. {test.items[i]}</span></CardTitle></CardHeader>
        <CardContent><div role="radiogroup" aria-labelledby="question" className="space-y-2">{test.options.map((o) => (
          <label key={o.score} className="flex cursor-pointer items-center gap-3 rounded-lg border p-3 text-sm has-[:checked]:border-primary has-[:checked]:bg-primary-soft">
            <input type="radio" name={`q${i}`} checked={answers[i] === o.score} onChange={() => setAnswers(answers.map((a, j) => (j === i ? o.score : a)))} />{o.label}</label>
        ))}</div></CardContent></Card>
      {error != null && <ErrorMsg error={error} />}
      <div className="flex gap-2">
        <Button variant="outline" disabled={i === 0} onClick={() => setI(i - 1)}>{t("scrBack")}</Button>
        {last ? <Button disabled={busy || answers.some((a) => a === null)} onClick={() => void send()}>{t("scrFinish")}</Button> : <Button disabled={answers[i] === null} onClick={() => setI(i + 1)}>{t("scrNext")}</Button>}
      </div>
      <p className="text-xs text-muted-foreground">{test.source}</p>
    </div>
  );
}

function Body() {
  const { type } = useParams();
  const tests = useFetch<Schemas["InstrumentsOut"]>("/screening/instruments");
  if (!type) return <List />;
  if (tests.loading) return <Loading />;
  const test = tests.data?.items.find((x) => x.type === type);
  return test ? <Questions key={type} test={test} /> : <ErrorMsg error={tests.error ?? new Error("Questionnaire not found")} />;
}
export default function Screening() { return <RequireClient><Body /></RequireClient>; }
