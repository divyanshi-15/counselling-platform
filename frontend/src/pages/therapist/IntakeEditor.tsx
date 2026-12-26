import { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { ErrorMsg, Loading } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { Question } from "../client/Intake";
import { Shell, type Schemas } from "./common";

type Item = Schemas["QuestionIn"];
const KINDS: [NonNullable<Item["type"]>, string][] = [["long_text", "Long answer"], ["text", "Short answer"], ["yes_no", "Yes or no"], ["choice", "Pick one"]];
const MAX = 25;
const READY = ["What would you like help with?", "How are you sleeping?", "Are you seeing a psychiatrist or another counsellor at the moment?", "Who do you live with?", "Who should we call in an emergency? (name and number)", "What would you like to be different in three months?"];
const fresh = (label = ""): Item => ({ id: `q${crypto.randomUUID().slice(0, 8)}`, label, type: "long_text", required: false, options: [] });

function Edit({ q, n, last, set, move, remove }: { q: Item; n: number; last: boolean; set: (q: Item) => void; move: (by: number) => void; remove: () => void }) {
  return (
    <li className="space-y-3 rounded-xl border p-4">
      <div className="flex items-center gap-1"><span className="mr-auto text-sm font-medium">Question {n}</span>
        <Button type="button" variant="ghost" disabled={n === 1} aria-label={`Move question ${n} up`} onClick={() => move(-1)}><ArrowUp className="h-4 w-4" /></Button>
        <Button type="button" variant="ghost" disabled={last} aria-label={`Move question ${n} down`} onClick={() => move(1)}><ArrowDown className="h-4 w-4" /></Button>
        <Button type="button" variant="ghost" disabled={n === 1 && last} aria-label={`Remove question ${n}`} onClick={remove}><Trash2 className="h-4 w-4" /></Button></div>
      <div className="space-y-1"><Label htmlFor={`${q.id}-label`}>What do you want to ask?</Label><Input id={`${q.id}-label`} required maxLength={300} value={q.label} onChange={(e) => set({ ...q, label: e.target.value })} /></div>
      <div className="flex flex-wrap items-end gap-4">
        <div className="space-y-1"><Label htmlFor={`${q.id}-type`}>Kind of answer</Label>
          <select id={`${q.id}-type`} className="h-10 rounded-md border bg-background px-3 text-sm" value={q.type} onChange={(e) => set({ ...q, type: e.target.value as Item["type"] })}>{KINDS.map(([k, text]) => <option key={k} value={k}>{text}</option>)}</select></div>
        <label className="flex h-10 items-center gap-2 text-sm"><input type="checkbox" checked={q.required} onChange={(e) => set({ ...q, required: e.target.checked })} />Must be answered</label>
      </div>
      {q.type === "choice" && <div className="space-y-1"><Label htmlFor={`${q.id}-options`}>Choices, one on each line</Label><Textarea id={`${q.id}-options`} required rows={4} value={(q.options ?? []).join("\n")} onChange={(e) => set({ ...q, options: e.target.value.split("\n") })} /></div>}
    </li>
  );
}

function Body() {
  const { data, error, loading } = useFetch<Schemas["QuestionsOut"]>("/therapists/me/intake-form");
  const [items, setItems] = useState<Item[]>([]);
  const [tried, setTried] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  useEffect(() => { if (data) setItems(data.fields); }, [data]);
  useEffect(() => {
    if (!dirty) return;
    const stay = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", stay);
    return () => window.removeEventListener("beforeunload", stay);
  }, [dirty]);
  if (error != null) return <ErrorMsg error={error} />;
  if (loading || !data) return <Loading />;
  const change = (next: Item[]) => { setItems(next); setDirty(true); setSaved(false); };
  const swap = (i: number, by: number) => { const next = [...items]; [next[i], next[i + by]] = [next[i + by], next[i]]; change(next); };
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setFailed(null);
    const fields = items.map((q) => ({ ...q, options: (q.options ?? []).map((o) => o.trim()).filter(Boolean) }));
    try { setItems((await api<Schemas["QuestionsOut"]>("/therapists/me/intake-form", { method: "PUT", json: { fields } })).fields); setSaved(true); setDirty(false); }
    catch (err) { setFailed(err); } finally { setBusy(false); }
  }
  const unused = READY.filter((r) => !items.some((q) => q.label === r));
  return (<>
    <PageHeader title="Intake form" subtitle="What new clients answer before you first meet. Forms already sent keep the questions they were asked." />
    {!data.own && !saved && <p className="rounded-xl bg-primary-soft p-3 text-sm">These are the standard questions, used until you save your own. Clients who use Saarthi in Hindi see them in Hindi. Your own questions are shown exactly as you write them.</p>}
    <div className="grid items-start gap-5 xl:grid-cols-2">
      <form onSubmit={(e) => void save(e)} className="space-y-4">
        <ol className="space-y-3">{items.map((q, i) => <Edit key={q.id} q={q} n={i + 1} last={i === items.length - 1} set={(n) => change(items.map((x, j) => (j === i ? n : x)))} move={(by) => swap(i, by)} remove={() => change(items.filter((_, j) => j !== i))} />)}</ol>
        {items.length < MAX && <div className="space-y-2"><Button type="button" variant="outline" onClick={() => change([...items, fresh()])}><Plus className="mr-1 h-4 w-4" />Add a question</Button>
          {unused.length > 0 && <div className="flex flex-wrap gap-2 text-sm"><span className="w-full text-muted-foreground">Or start from one of these:</span>{unused.map((r) => <button key={r} type="button" className="rounded-full border px-3 py-1.5 hover:bg-muted" onClick={() => change([...items, fresh(r)])}>{r}</button>)}</div>}</div>}
        {failed != null && <ErrorMsg error={failed} />}
        <div className="flex items-center gap-3"><Button disabled={busy || (!dirty && data.own)}>{busy ? "Saving…" : "Save form"}</Button>{saved && <p role="status" className="text-sm">Saved. New clients see these questions from now on.</p>}</div>
      </form>
      <Card><CardHeader><CardTitle>What your client sees</CardTitle></CardHeader><CardContent className="space-y-4">
        {items.map((q) => <Question key={q.id} f={{ ...q, id: `preview-${q.id}`, label: q.label || "…", options: (q.options ?? []).filter((o) => o.trim()) }} value={tried[q.id] ?? ""} onChange={(v) => setTried({ ...tried, [q.id]: v })} />)}
        <p className="text-xs text-muted-foreground">Answers are checked for signs of crisis. If you ask about self-harm, any answer except a plain no shows the client the Tele-MANAS number and alerts you.</p></CardContent></Card>
    </div></>);
}
export default function IntakeEditor() { return <Shell><Body /></Shell>; }
