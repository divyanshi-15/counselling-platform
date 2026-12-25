import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spark } from "@/components/charts";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { dayText } from "@/lib/utils";
import { useFetch } from "@/lib/useFetch";
import { Item9Chip } from "./Overnight";
import { fmt, type Schemas } from "./common";

const day = (iso: string) => dayText(iso, document.documentElement.lang);
const select = "h-10 w-full rounded-md border bg-background px-3 text-sm";

export function Screening({ clientId }: { clientId: string }) {
  const url = `/clients/${clientId}/screenings`;
  const { data, error, reload } = useFetch<Schemas["ScreeningsOut"]>(url);
  const tests = useFetch<Schemas["InstrumentsOut"]>("/screening/instruments");
  const [type, setType] = useState("PHQ9");
  const [due, setDue] = useState("");
  const [scores, setScores] = useState<string[] | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const [alert, setAlert] = useState(false);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data || !tests.data) return <Loading />;
  const test = tests.data.items.find((t) => t.type === type)!;
  const run = (p: Promise<unknown>) => { setFailed(null); setBusy(true); return p.then(() => { reload(); return true; }).catch((e) => { setFailed(e); return false; }).finally(() => setBusy(false)); };
  async function record(e: React.FormEvent) {
    e.preventDefault(); setAlert(false);
    await run(api<Schemas["AssessmentOut"]>(`/clients/${clientId}/assessments`, { method: "POST", json: { type, item_scores: scores!.map(Number) } }).then((r) => { setAlert(!!r.risk_alert); setScores(null); }));
  }
  const series = tests.data.items.flatMap((t) => ["DASS21", "PHQ9", "GAD7"].includes(t.type) ? [] : [{ t, points: data.results.filter((r) => r.type === t.type).reverse() }]).filter((s) => s.points.length > 1);
  return (
    <div className="space-y-4 text-sm">
      <form className="grid items-end gap-3 sm:grid-cols-[1fr_auto_auto_auto]" onSubmit={(e) => { e.preventDefault(); void run(api(url, { method: "POST", json: { type, due_on: due || null } })); }}>
        <div className="space-y-1"><Label htmlFor="scr-type">Questionnaire</Label><select id="scr-type" className={select} value={type} onChange={(e) => { setType(e.target.value); setScores(null); }}>{tests.data.items.map((t) => <option key={t.type} value={t.type}>{t.name}: {t.about}</option>)}</select></div>
        <div className="space-y-1"><Label htmlFor="scr-due">Due (optional)</Label><Input id="scr-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} /></div>
        <Button disabled={busy}>Send to client</Button>
        <Button type="button" variant="outline" onClick={() => setScores(scores ? null : test.items.map(() => String(test.options[0].score)))}>{scores ? "Close" : "Enter scores"}</Button>
      </form>
      {scores && (
        <form onSubmit={(e) => void record(e)} className="space-y-3 rounded-lg border p-3">
          <p>For a questionnaire filled in on paper or read out in a session. Scores run from {test.options[0].score} to {test.options[test.options.length - 1].score}.</p>
          <div className="grid grid-cols-5 gap-2 sm:grid-cols-9">{scores.map((s, i) => (
            <div key={i} className="space-y-1"><Label htmlFor={`i${i}`} className="text-xs" title={test.items[i]}>Item {i + 1}</Label>
              <Input id={`i${i}`} type="number" min={test.options[0].score} max={test.options[test.options.length - 1].score} required value={s} onChange={(e) => setScores(scores.map((x, j) => (j === i ? e.target.value : x)))} /></div>
          ))}</div>
          <Button disabled={busy}>Record score</Button>
        </form>
      )}
      {failed != null && <ErrorMsg error={failed} />}
      {alert && <p role="alert" className="rounded-md border-2 border-red-600 bg-red-50 p-3 font-medium text-red-800">Item 9 is above 0. A high-priority risk alert was raised on your Today page.</p>}
      {data.open.map((r) => <p key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed p-3"><span>{r.name}: waiting for the client{r.due_on ? `, due ${day(r.due_on)}` : ""}</span><Button variant="ghost" disabled={busy} onClick={() => void run(api(`${url}/${r.id}`, { method: "DELETE" }))}>Withdraw</Button></p>)}
      {series.length > 0 && <div className="grid gap-3 sm:grid-cols-2">{series.map(({ t, points }) => (
        <figure key={t.type} className="rounded-lg border p-3"><figcaption className="font-medium">{t.name}</figcaption>
          <div className="h-16" role="img" aria-label={`${t.name} from ${points[0].scales[0].score} to ${points[points.length - 1].scales[0].score} over ${points.length} readings`}><Spark name={t.name} data={points.map((p) => ({ label: day(p.taken_at), value: p.scales[0].score }))} /></div></figure>
      ))}</div>}
      {data.results.length === 0 ? <Empty>No results yet.</Empty> : (
        <ul className="space-y-1">{(all ? data.results : data.results.slice(0, 6)).map((r) => (
          <li key={r.id}><details className="rounded border p-2"><summary className="cursor-pointer"><span>{r.name} · {fmt(r.taken_at)} · </span><span className="font-medium">{r.scales.map((s) => `${s.name === "Total" ? "" : `${s.name} `}${s.score}/${s.max} (${s.band})`).join(" · ")}</span> {r.item9_positive && <Item9Chip />}</summary>
            <ol className="mt-2 list-decimal space-y-1 pl-6 text-muted-foreground">{tests.data!.items.find((t) => t.type === r.type)!.items.map((q, i) => <li key={i}>{q} <span className="font-medium text-foreground">{r.answers?.[i]}</span></li>)}</ol></details></li>
        ))}</ul>
      )}
      {!all && data.results.length > 6 && <Button variant="ghost" onClick={() => setAll(true)}>Show all {data.results.length} results</Button>}
      <p className="text-muted-foreground">{data.note}</p>
    </div>
  );
}

function Feedback({ url, id, onDone }: { url: string; id: number; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  if (!open) return <Button variant="ghost" onClick={() => setOpen(true)}>Give feedback</Button>;
  return (
    <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); setError(null); setBusy(true); api(`${url}/${id}/feedback`, { method: "POST", json: { text } }).then(onDone).catch(setError).finally(() => setBusy(false)); }}>
      <Label htmlFor={`fb${id}`}>Feedback to the client</Label><Textarea id={`fb${id}`} rows={2} maxLength={2000} required value={text} onChange={(e) => setText(e.target.value)} />
      {error != null && <ErrorMsg error={error} />}<Button variant="outline" disabled={busy || !text.trim()}>Send feedback</Button>
    </form>
  );
}

export function Homework({ clientId }: { clientId: string }) {
  const url = `/clients/${clientId}/homework`;
  const { data, error, reload } = useFetch<Schemas["HomeworkOut"]>(url);
  const library = useFetch<Schemas["ExerciseLibraryOut"]>("/exercises/library");
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [instructions, setInstructions] = useState("");
  const [due, setDue] = useState("");
  const [failed, setFailed] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const chosen = library.data?.items.find((x) => x.slug === kind);
  async function give(e: React.FormEvent) {
    e.preventDefault(); setFailed(null); setBusy(true);
    try {
      await api(url, { method: "POST", json: { ...(kind ? { exercise: kind } : { title }), instructions: instructions || null, due_on: due || null } });
      setTitle(""); setInstructions(""); setDue(""); reload();
    } catch (err) { setFailed(err); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-4 text-sm">
      <form onSubmit={(e) => void give(e)} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-[1fr_auto]">
          <div className="space-y-1"><Label htmlFor="hw-kind">What to give</Label><select id="hw-kind" className={select} value={kind} onChange={(e) => setKind(e.target.value)}><option value="">My own task</option>{library.data?.items.map((x) => <option key={x.slug} value={x.slug}>{x.title}</option>)}</select></div>
          <div className="space-y-1"><Label htmlFor="hw-due">Due (optional)</Label><Input id="hw-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} /></div>
        </div>
        {!kind && <div className="space-y-1"><Label htmlFor="hw-title">Task</Label><Input id="hw-title" required maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} /></div>}
        {chosen && <p className="text-muted-foreground">Asks: {chosen.questions.join(" · ")}</p>}
        <div className="space-y-1"><Label htmlFor="hw-text">Instructions (optional)</Label><Textarea id="hw-text" rows={2} maxLength={2000} value={instructions} onChange={(e) => setInstructions(e.target.value)} /></div>
        {failed != null && <ErrorMsg error={failed} />}
        <Button disabled={busy}>Give homework</Button>
      </form>
      {data.items.length === 0 ? <Empty>No homework yet.</Empty> : (
        <ul className="space-y-2">{data.items.map((h) => (
          <li key={h.id} className="space-y-2 rounded-lg border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-medium">{h.title}</span>
              <span className="flex items-center gap-2">{h.due_on && <span className="text-muted-foreground">due {day(h.due_on)}</span>}<Badge className={h.overdue ? "border-amber-400 text-amber-800" : ""}>{h.overdue ? "overdue" : h.status}</Badge></span></div>
            {h.instructions && <p className="whitespace-pre-wrap text-muted-foreground">{h.instructions}</p>}
            {h.responses.map((r) => (
              <details key={r.id}><summary className="cursor-pointer">Answered {fmt(r.completed_at)}{r.flagged ? " · risk language" : ""}</summary>
                <dl className="mt-2 space-y-1">{r.answers.map((a, i) => <div key={i}><dt className="text-muted-foreground">{a.question}</dt><dd className="whitespace-pre-wrap">{a.answer}</dd></div>)}</dl></details>
            ))}
            {h.responses[0] && (h.responses[0].feedback ? <p className="border-l-2 border-primary pl-3">Your feedback: {h.responses[0].feedback}</p> : <Feedback url={url} id={h.id} onDone={reload} />)}
            {h.responses.length === 0 && <ConfirmButton label="Take back" question="Remove this homework?" yes="Yes, remove" no="Keep it" onConfirm={() => api(`${url}/${h.id}`, { method: "DELETE" }).then(reload)} />}
          </li>
        ))}</ul>
      )}
    </div>
  );
}
