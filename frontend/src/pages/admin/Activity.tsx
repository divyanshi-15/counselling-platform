import { useState } from "react";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { fmt, type Schemas } from "../client/common";
import { RequireAdmin } from "./Admin";

const ABOUT: [string, string][] = [["", "Everything"], ["account", "Accounts"], ["practice", "Practices"], ["therapist", "Therapists"], ["booking", "Sessions"], ["invoice", "Invoices"], ["programme", "Companies"], ["pending_action", "Approvals"]];
const words = (action: string) => action.replace(/[._]/g, " ").replace(/^./, (c) => c.toUpperCase());

function Check() {
  const [mark, setMark] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [r, setR] = useState<Schemas["LogCheckOut"] | null>(null);
  async function go(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setR(await api<Schemas["LogCheckOut"]>("/admin/activity/check", { method: "POST", json: { checkpoint: mark.trim() || null } })); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <Card><CardHeader><CardTitle>Has anyone changed this log?</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      <p className="text-muted-foreground">Entries cannot be edited or removed here. Each one is also sealed to the one before it, so a change made directly in the database shows up. This is checked every night too.</p>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => void go(e)}><div className="min-w-64 flex-1 space-y-1"><Label htmlFor="mark">A checkpoint you kept earlier (optional)</Label><Input id="mark" value={mark} onChange={(e) => setMark(e.target.value)} autoComplete="off" /></div><Button disabled={busy}>{busy ? "Checking…" : "Check the log"}</Button></form>
      {error != null && <ErrorMsg error={error} />}
      {r && <div role="status" className={`flex gap-3 rounded-xl p-3 ${r.ok ? "bg-primary-soft" : "border border-destructive"}`}>{r.ok ? <ShieldCheck className="h-5 w-5 shrink-0" aria-hidden /> : <ShieldAlert className="h-5 w-5 shrink-0 text-destructive" aria-hidden />}
        <div className="space-y-1"><p className="font-medium">{r.ok ? `All ${r.sealed} sealed entries are as they were written.` : r.problem}</p>
          {r.waiting > 0 && <p>{r.waiting} newer {r.waiting === 1 ? "entry is" : "entries are"} waiting to be sealed.</p>}
          {r.checkpoint && <p>Keep this checkpoint somewhere outside Saarthi and enter it next time: <span className="break-all font-mono">{r.checkpoint}</span></p>}</div></div>}
    </CardContent></Card>
  );
}

function Body() {
  const [about, setAbout] = useState("");
  const [older, setOlder] = useState<Schemas["ActivityItem"][]>([]);
  const [more, setMore] = useState<boolean | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const { data, error } = useFetch<Schemas["ActivityOut"]>("/admin/activity", { about });
  if (error != null) return <ErrorMsg error={error} />;
  const items = [...(data?.items ?? []), ...older];
  const next = () => { setFailed(null); api<Schemas["ActivityOut"]>("/admin/activity", { params: { about, before: items[items.length - 1].id } }).then((d) => { setOlder([...older, ...d.items]); setMore(d.more); }).catch(setFailed); };
  return (
    <div className="space-y-5"><PageHeader title="Activity log" subtitle="Who did what across Saarthi. Clients are never named." /><Check />
      <div className="space-y-1"><Label htmlFor="about">Show</Label><br /><select id="about" className="h-10 rounded-md border bg-background px-3 text-sm" value={about} onChange={(e) => { setAbout(e.target.value); setOlder([]); setMore(null); }}>{ABOUT.map(([k, text]) => <option key={k} value={k}>{text}</option>)}</select></div>
      {!data ? <Loading /> : items.length === 0 ? <Empty>Nothing here yet.</Empty> : <ul className="divide-y rounded-xl border bg-card text-sm">{items.map((a) => (
        <li key={a.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 p-3"><span className="font-medium">{words(a.action)}</span><span className="text-muted-foreground">{a.who} · {a.about}</span><span className="ml-auto text-xs text-muted-foreground">{fmt(a.at)}{!a.sealed && " · not sealed yet"}</span></li>))}</ul>}
      {failed != null && <ErrorMsg error={failed} />}{(more ?? data?.more) && <Button variant="outline" onClick={next}>Show older</Button>}
    </div>
  );
}
export default function Activity() { return <RequireAdmin><Body /></RequireAdmin>; }
