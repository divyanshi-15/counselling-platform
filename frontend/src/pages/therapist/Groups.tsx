import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { GroupFacts } from "@/components/Groups";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { fmt, Shell, type Schemas } from "./common";

const START = { title: "", description: "", language: "en", place: "", capacity: "6", fee: "", first: "", length_minutes: "60", meetings: "6" };

function NewGroup({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState(START);
  const [online, setOnline] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const field = (k: keyof typeof START, label: string, extra: object = {}) => <div className="space-y-1"><Label htmlFor={`g-${k}`}>{label}</Label><Input id={`g-${k}`} required value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} /></div>;
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      await api("/therapists/me/groups", { method: "POST", json: { title: f.title, description: f.description, language: f.language, place: online ? null : f.place, capacity: Number(f.capacity), fee: f.fee || "0",
        first_meeting: new Date(f.first).toISOString(), length_minutes: Number(f.length_minutes), meetings: Number(f.meetings) } });
      setF(START); onDone();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <Card><CardHeader><CardTitle>New group</CardTitle></CardHeader><CardContent><form className="space-y-3 text-sm" onSubmit={(e) => void save(e)}>
      {field("title", "Name of the group", { minLength: 3, maxLength: 100 })}
      <div className="space-y-1"><Label htmlFor="g-description">What it is about</Label><Textarea id="g-description" required minLength={10} maxLength={1000} rows={3} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /><p className="text-muted-foreground">Shown publicly.</p></div>
      <div className="grid gap-3 sm:grid-cols-3">
        {field("first", "First meeting", { type: "datetime-local" })}{field("meetings", "Weekly meetings", { type: "number", min: 1, max: 26 })}{field("length_minutes", "Minutes each", { type: "number", min: 30, max: 180 })}
        {field("capacity", online ? "Members (at most 7 online)" : "Members", { type: "number", min: 2, max: online ? 7 : 30 })}{field("fee", "Fee for the whole group (₹)", { type: "number", min: 0, step: "0.01", required: false, placeholder: "0" })}
        <div className="space-y-1"><Label htmlFor="g-language">Language</Label><select id="g-language" className="h-10 w-full rounded-md border bg-background px-3" value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })}><option value="en">English</option><option value="hi">Hindi</option></select></div>
      </div>
      <fieldset className="flex flex-wrap items-center gap-4"><legend className="sr-only">Where it meets</legend><label className="flex items-center gap-2"><input type="radio" name="where" checked={online} onChange={() => setOnline(true)} />Online, in Saarthi</label><label className="flex items-center gap-2"><input type="radio" name="where" checked={!online} onChange={() => setOnline(false)} />In person</label></fieldset>
      {!online && field("place", "Address", { minLength: 3, maxLength: 200 })}
      {error != null && <ErrorMsg error={error} />}<Button disabled={busy}>Open group</Button></form></CardContent></Card>
  );
}

function One({ id, onChange }: { id: number; onChange: () => void }) {
  const { data, error, reload } = useFetch<Schemas["RosterOut"]>(`/therapists/me/groups/${id}`);
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const g = data.group, base = `/therapists/me/groups/${id}`;
  const done = () => { reload(); onChange(); };
  return (
    <div className="space-y-4 border-t pt-4 text-sm">
      <div><h3 className="font-semibold">Members ({data.members.length} of {g.capacity})</h3>
        {data.members.length === 0 ? <p className="text-muted-foreground">Nobody has joined yet.</p> : <ul>{data.members.map((m) => <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 border-b py-2"><span>{m.name}{m.shown_name !== m.name && <span className="text-muted-foreground"> (shown as {m.shown_name})</span>} {m.paid && <Badge>{m.paid === "due" ? "not paid" : m.paid}</Badge>}</span>
          <ConfirmButton label="Remove" question="Remove them from the group? Their invoice stays as it is." yes="Yes, remove" no="Keep them" onConfirm={() => api(`${base}/members/${m.id}/remove`, { method: "POST" }).then(done)} /></li>)}</ul>}</div>
      <div><h3 className="font-semibold">Meetings</h3><ul>{g.meetings.map((m) => { const over = new Date(m.ends_at) < new Date(); return <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 border-b py-2"><span>{fmt(m.starts_at)}</span>
        {m.cancelled ? <Badge>cancelled</Badge> : over ? <Badge>finished</Badge> : <span className="flex gap-2">{!g.place && <Button variant="outline" asChild><Link to={`/therapist/group-session/${m.id}`}>Join</Link></Button>}
          <ConfirmButton label="Cancel" question="Cancel this meeting? Every member is told." yes="Yes, cancel it" no="Keep it" onConfirm={() => api(`${base}/meetings/${m.id}/cancel`, { method: "POST" }).then(done)} /></span>}</li>; })}</ul></div>
      <Button variant="outline" onClick={() => { setFailed(null); api(`${base}/open`, { method: "PUT", json: { open: !g.open } }).then(done).catch(setFailed); }}>{g.open ? "Stop taking new members" : "Take new members"}</Button>
      {failed != null && <ErrorMsg error={failed} />}
    </div>
  );
}

function Body() {
  const { data, error, reload } = useFetch<Schemas["GroupsOut"]>("/therapists/me/groups");
  const [making, setMaking] = useState(false);
  const [open, setOpen] = useState(0);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  return (
    <div className="space-y-4"><PageHeader title="Groups" />
      <p className="text-sm text-muted-foreground">Members see each other's chosen name only. Joining a group does not open someone's records to you.</p>
      <Button variant="outline" aria-expanded={making} onClick={() => setMaking(!making)}>{making ? "Close" : "Start a group"}</Button>
      {making && <NewGroup onDone={() => { setMaking(false); reload(); }} />}
      {data.items.length === 0 && !making && <Empty>You do not run any groups yet.</Empty>}
      {data.items.map((g) => <Card key={g.id}><CardHeader><CardTitle className="flex items-center gap-2">{g.title}{!g.open && <Badge>closed to new members</Badge>}</CardTitle></CardHeader><CardContent className="space-y-3"><GroupFacts g={g} />
        <Button variant="outline" aria-expanded={open === g.id} onClick={() => setOpen(open === g.id ? 0 : g.id)}>{open === g.id ? "Close" : `Members and meetings (${g.capacity - g.spots_left} of ${g.capacity})`}</Button>
        {open === g.id && <One id={g.id} onChange={reload} />}</CardContent></Card>)}
    </div>
  );
}
export default function Groups() { return <Shell><Body /></Shell>; }
