import { useState } from "react";
import { Link } from "react-router-dom";
import { NameWithAvatar } from "@/components/Avatar";
import { ConfirmButton } from "@/components/ConfirmButton";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { fmt, Shell, type Schemas } from "./common";

type Out = Schemas["ImportOut"];
type Row = Schemas["ImportRow"];

const PROBLEMS: Record<NonNullable<Row["problem"]>, string> = {
  no_email: "Needs a valid email address", no_name: "Needs a name", bad_sessions: "Sessions must be a number up to 100", twice: "This address is in the list twice" };
const STATES: Record<Row["status"], string> = { ready: "Ready to invite", again: "Invited before, gets a new link", client: "Already your client", invited: "Invited", problem: "" };

function Share({ row }: { row: Row }) {
  const [copied, setCopied] = useState(false);
  if (!row.link) return null;
  const text = `Hello ${row.name}, I now use Saarthi for our sessions. Please set up your space here: ${row.link}`;
  return (
    <span className="flex flex-wrap gap-2">
      <Button variant="outline" onClick={() => void navigator.clipboard.writeText(row.link!).then(() => setCopied(true))}>{copied ? "Copied" : "Copy link"}</Button>
      {row.phone && <Button variant="outline" asChild><a href={`https://wa.me/${row.phone}?text=${encodeURIComponent(text)}`} target="_blank" rel="noreferrer">WhatsApp</a></Button>}
    </span>
  );
}

function Import({ onDone }: { onDone: () => void }) {
  const [text, setText] = useState("");
  const [out, setOut] = useState<Out | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function run(send: boolean) {
    setBusy(true); setError(null);
    try { setOut(await api<Out>("/therapists/me/clients/import", { method: "POST", json: { text, send } })); if (send) onDone(); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  const change = (v: string) => { setText(v); setOut(null); };
  const ready = out?.items.filter((r) => r.status === "ready" || r.status === "again").length ?? 0;
  return (
    <Card><CardHeader><CardTitle>Bring your clients</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      <p className="text-muted-foreground">Copy the rows from your spreadsheet and paste them here, or choose a CSV file. Each client needs a name and an email address. A phone number and the number of sessions they have already paid for are optional.</p>
      {!out?.sent && <>
        <div className="space-y-1"><Label htmlFor="list">Your list</Label>
          <Textarea id="list" rows={6} className="font-mono" placeholder={"Name, Email, Phone, Sessions left\nAsha Rao, asha@example.com, 98450 12345, 3"} value={text} onChange={(e) => change(e.target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="file">Or a CSV file</Label><Input id="file" type="file" accept=".csv,.tsv,.txt,text/csv" onChange={(e) => void e.target.files?.[0]?.text().then(change)} /></div>
      </>}
      {out && (
        <ul className="divide-y rounded-lg border" aria-label="Clients in this list">{out.items.map((r) => (
          <li key={r.line} className="flex flex-wrap items-center justify-between gap-2 p-3">
            <span className="min-w-0"><span className="font-medium">{r.name || `Row ${r.line}`}</span><span className="block break-all text-muted-foreground">{r.email}{r.sessions_paid > 0 && ` · ${r.sessions_paid} paid sessions`}</span></span>
            {r.problem ? <span className="font-medium text-destructive">Row {r.line}: {PROBLEMS[r.problem]}</span> : r.link ? <Share row={r} /> : <Badge>{STATES[r.status]}</Badge>}
          </li>))}</ul>
      )}
      {error != null && <ErrorMsg error={error} />}
      {out?.sent ? <><p role="status">Invitations are on their way by email. The links are shown only once, so copy any you want to send yourself.</p><Button variant="outline" onClick={() => change("")}>Add more clients</Button></>
        : out ? <div className="flex flex-wrap gap-2"><Button disabled={busy || ready === 0} onClick={() => void run(true)}>{ready === 1 ? "Invite 1 client" : `Invite ${ready} clients`}</Button><Button variant="outline" disabled={busy} onClick={() => setOut(null)}>Change the list</Button></div>
          : <Button disabled={busy || !text.trim()} onClick={() => void run(false)}>Check the list</Button>}
      <p className="text-muted-foreground">Nothing is sent until you have checked the list. You see a client's records only after they accept.</p>
    </CardContent></Card>
  );
}

function Body() {
  const { data, error, reload } = useFetch<Schemas["MyClientsOut"]>("/therapists/me/clients");
  const [adding, setAdding] = useState(false);
  const [find, setFind] = useState("");
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const shown = data.clients.filter((c) => c.name.toLowerCase().includes(find.trim().toLowerCase()));
  return (
    <div className="space-y-5">
      <PageHeader title="Clients" subtitle="Everyone you work with, in one list." action={<Button variant={adding ? "outline" : "default"} aria-expanded={adding} onClick={() => setAdding(!adding)}>{adding ? "Close" : "Bring your clients"}</Button>} />
      {adding && <Import onDone={reload} />}
      {data.clients.length > 5 && <Input aria-label="Find a client" placeholder="Find a client" value={find} onChange={(e) => setFind(e.target.value)} />}
      {data.clients.length === 0 ? <Empty>No clients yet. Bring the ones you already work with, or wait for the first booking.</Empty> : (
        <ul className="divide-y rounded-2xl border bg-card">{shown.map((c) => (
          <li key={c.id}><Link to={`/therapist/clients/${c.id}`} className="flex flex-wrap items-center justify-between gap-2 p-4 hover:bg-primary-soft">
            <NameWithAvatar name={c.name}><span className="font-medium">{c.name}</span></NameWithAvatar>
            <span className="text-sm text-muted-foreground">{c.next_session ? `Next: ${fmt(c.next_session)}` : c.last_session ? `Last: ${fmt(c.last_session)}` : "No sessions yet"}{c.sessions_left > 0 && ` · ${c.sessions_left} paid sessions left`}</span></Link></li>))}</ul>)}
      {data.invites.length > 0 && <section className="space-y-2"><h2 className="text-lg font-semibold">Invitations</h2>
        <ul className="divide-y rounded-2xl border bg-card">{data.invites.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 p-4 text-sm"><span className="min-w-0"><span className="font-medium">{i.name}</span><span className="block break-all text-muted-foreground">{i.email} · invited {fmt(i.created_at)}</span></span>
            <span className="flex flex-wrap items-center gap-2"><Badge>{i.status === "pending" ? "waiting" : i.status}</Badge>
              <ConfirmButton label="Remove" question="Remove this invitation? Its link stops working." yes="Yes, remove" no="Keep it" onConfirm={() => api(`/therapists/me/clients/invites/${i.id}`, { method: "DELETE" }).then(reload)} /></span></li>))}</ul></section>}
    </div>
  );
}
export default function Clients() { return <Shell><Body /></Shell>; }
