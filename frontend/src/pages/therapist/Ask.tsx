import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import type { Schemas } from "./common";

const IDEAS = ["What did we agree last time?", "How have the scores changed?", "What homework is still open?"];

/** One question at a time about this client's records. Answers are not saved. */
export function Ask({ clientId }: { clientId: string }) {
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState("");
  const [out, setOut] = useState<Schemas["AskOut"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function ask(question: string) {
    setQ(question); setBusy(true); setError(null); setOut(null); setAsked(question);
    try { setOut(await api<Schemas["AskOut"]>(`/clients/${clientId}/ask`, { method: "POST", json: { question } })); } catch (e) { setError(e); } finally { setBusy(false); }
  }
  const cited = new Set(out?.points.flatMap((p) => p.refs));
  const show = (ref: string) => { const el = document.getElementById(`rec-${ref}`) as HTMLDetailsElement | null; if (el) { el.open = true; el.scrollIntoView({ block: "center" }); } };
  return (
    <div className="space-y-3 text-sm">
      <p className="text-muted-foreground">Looks only in your own notes, plan, scores, homework and what this client shared with you. The question and the answer are not saved.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void ask(q.trim()); }}>
        <div className="min-w-0 flex-1 space-y-1"><Label htmlFor="ask-q">Your question</Label><Input id="ask-q" required minLength={3} maxLength={500} value={q} onChange={(e) => setQ(e.target.value)} /></div><Button disabled={busy || q.trim().length < 3}>{busy ? "Looking…" : "Ask"}</Button></form>
      {!out && !busy && <div className="flex flex-wrap gap-2">{IDEAS.map((i) => <Button key={i} type="button" variant="outline" className="h-auto whitespace-normal py-1 text-left" onClick={() => void ask(i)}>{i}</Button>)}</div>}
      {error != null && <ErrorMsg error={error} />}
      {out && <div role="status" className="space-y-3">
        <p className="font-medium">{asked}</p>
        {out.message && <p className={out.status === "risk_stop" ? "rounded-md border-2 border-destructive p-3 font-medium" : ""}>{out.message}</p>}
        {out.points.length > 0 && <><Badge>AI answer, please confirm</Badge><ul className="list-disc space-y-1 pl-5">{out.points.map((p) => <li key={p.text}>{p.text} {p.refs.map((r) => <button key={r} type="button" className="mr-1 text-primary underline" onClick={() => show(r)}>[{r}]</button>)}</li>)}</ul></>}
        <div className="space-y-1">{out.records.filter((r) => !out.points.length || cited.has(r.ref)).map((r) => <details key={r.ref} id={`rec-${r.ref}`} className="rounded-md border p-2"><summary className="cursor-pointer">[{r.ref}] {r.title}{r.when && `, ${new Date(`${r.when}T00:00:00Z`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })}`}</summary><p className="whitespace-pre-wrap pt-2">{r.text}</p></details>)}</div>
        {out.records.length === 0 && <p className="text-muted-foreground">There are no records for this client yet.</p>}
      </div>}
    </div>
  );
}
