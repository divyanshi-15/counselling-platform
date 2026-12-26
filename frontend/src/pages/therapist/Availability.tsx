import { useSearchParams } from "react-router-dom";
import { ConfirmButton } from "@/components/ConfirmButton";
import { useState } from "react";
import { X } from "lucide-react";
import { dayName } from "@/components/Waitlist";
import { PageHeader } from "@/components/PageHeader";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { abroad } from "@/lib/utils";
import { useFetch } from "@/lib/useFetch";
import { Shell, fmt, type Schemas } from "./common";

const SLOT_MINUTES = 50;
const dayOf = (d: string) => new Date(`${d}T00:00`).toLocaleDateString([], { dateStyle: "medium" });

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function Weekly({ onDone }: { onDone: () => void }) {
  const [days, setDays] = useState([0, 1, 2, 3, 4]);
  const [f, setF] = useState({ start: "10:00", end: "17:00", length_minutes: "50", gap_minutes: "10", weeks: "4" });
  const [msg, setMsg] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const field = (k: keyof typeof f, label: string, extra: object) => <div className="space-y-1"><Label htmlFor={k}>{label}</Label><Input id={k} required value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} /></div>;
  async function add(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null); setMsg("");
    try {
      const r = await api<Schemas["WeeklyOut"]>("/therapists/me/availability/weekly", { method: "POST", json: { days, ...f } });
      setMsg(`Added ${r.added} slots.${r.skipped ? ` ${r.skipped} overlapped your calendar and were left out.` : ""}${r.days_off ? ` ${r.days_off} day${r.days_off > 1 ? "s" : ""} of time off left free.` : ""}`); onDone();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={(e) => void add(e)} className="space-y-3">
      <fieldset className="flex flex-wrap gap-2"><legend className="mb-1 text-sm font-medium">Days</legend>{DAYS.map((d, i) => (
        <label key={d} className="cursor-pointer rounded-full border px-3 py-2 text-sm has-[:checked]:border-primary has-[:checked]:bg-primary-soft has-[:focus-visible]:ring-2"><input type="checkbox" className="sr-only" checked={days.includes(i)} onChange={() => setDays(days.includes(i) ? days.filter((x) => x !== i) : [...days, i])} />{d}</label>))}</fieldset>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">{field("start", "From", { type: "time" })}{field("end", "To", { type: "time" })}{field("length_minutes", "Session (min)", { type: "number", min: 20, max: 180 })}{field("gap_minutes", "Break (min)", { type: "number", min: 0, max: 120 })}{field("weeks", "Weeks ahead", { type: "number", min: 1, max: 12 })}</div>
      <p className="text-sm text-muted-foreground">Times are Indian Standard Time.</p>
      {error != null && <ErrorMsg error={error} />}{msg && <p role="status" className="text-sm">{msg}</p>}
      <Button disabled={busy || !days.length}>Add weekly hours</Button>
    </form>
  );
}

function TimeOff({ onDone }: { onDone: () => void }) {
  const off = useFetch<Schemas["TimeOffList"]>("/therapists/me/availability/time-off");
  const [first, setFirst] = useState("");
  const [last, setLast] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState<unknown>(null);
  async function go(e: React.FormEvent) {
    e.preventDefault(); setError(null); setMsg("");
    try {
      const r = await api<Schemas["TimeOffOut"]>("/therapists/me/availability/time-off", { method: "POST", json: { first_day: first, last_day: last } });
      setMsg(`Took ${r.removed} open slots off your calendar.${r.booked ? ` ${r.booked} booked session${r.booked > 1 ? "s stay" : " stays"}: cancel from Bookings if you need to.` : ""}`); off.reload(); onDone();
    } catch (err) { setError(err); }
  }
  return (
    <form onSubmit={(e) => void go(e)} className="space-y-3"><div className="flex flex-wrap items-end gap-3">
      <div className="space-y-1"><Label htmlFor="off-first">First day off</Label><Input id="off-first" type="date" required value={first} onChange={(e) => setFirst(e.target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="off-last">Last day off</Label><Input id="off-last" type="date" required min={first} value={last} onChange={(e) => setLast(e.target.value)} /></div>
      <Button variant="outline">Take time off</Button></div>
      {error != null && <ErrorMsg error={error} />}{msg && <p role="status" className="text-sm">{msg}</p>}
      {!!off.data?.items.length && <ul className="space-y-1 text-sm">{off.data.items.map((o) => <li key={o.id} className="flex flex-wrap items-center gap-2">{dayOf(o.first_day)}{o.last_day !== o.first_day && ` to ${dayOf(o.last_day)}`}
        <Button type="button" variant="ghost" onClick={() => { setError(null); api(`/therapists/me/availability/time-off/${o.id}`, { method: "DELETE" }).then(() => { setMsg("Weekly hours can be added on those days again."); off.reload(); }).catch(setError); }}>Work on these days after all</Button></li>)}</ul>}</form>
  );
}

function Body() {
  const { data, error, loading, reload } = useFetch<Schemas["MySlotsOut"]>("/therapists/me/availability");
  const [when, setWhen] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  async function add(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setActionError(null);
    const start = new Date(when);
    try {
      await api<Schemas["MySlotOut"]>("/therapists/me/availability", {
        method: "POST", json: { starts_at: start.toISOString(), ends_at: new Date(start.getTime() + SLOT_MINUTES * 60_000).toISOString() },
      });
      setWhen(""); reload();
    } catch (err) { setActionError(err); } finally { setBusy(false); }
  }
  async function remove(id: number) {
    setBusy(true); setActionError(null);
    try { await api(`/therapists/me/availability/${id}`, { method: "DELETE" }); reload(); }
    catch (err) { setActionError(err); } finally { setBusy(false); }
  }

  const byDay = new Map<string, Schemas["MySlotsOut"]["items"]>();
  data?.items.forEach((s) => {
    const day = new Date(s.starts_at).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
    byDay.set(day, [...(byDay.get(day) ?? []), s]);
  });
  return (
    <div className="space-y-4">
      <PageHeader title="Availability" />
      <Card><CardHeader><CardTitle>Weekly hours</CardTitle></CardHeader><CardContent><Weekly onDone={reload} /></CardContent></Card>
      <Card><CardHeader><CardTitle>Time off</CardTitle></CardHeader><CardContent><TimeOff onDone={reload} /></CardContent></Card>
      <GoogleCalendar />
      <Waiting />
      <form onSubmit={(e) => void add(e)} className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <Label htmlFor="slot-start">New slot starts ({SLOT_MINUTES} minutes)</Label>
          <Input id="slot-start" type="datetime-local" required value={when} onChange={(e) => setWhen(e.target.value)} />
        </div>
        <Button disabled={busy || !when}>Add slot</Button>
      </form>
      {abroad && <p className="text-sm text-muted-foreground">Your device is set to {abroad}: single slots and the list below follow that clock. Weekly hours are Indian time.</p>}
      {actionError != null && <ErrorMsg error={actionError} />}
      {loading && !data ? <Loading /> : error != null || !data ? <ErrorMsg error={error} /> : data.items.length === 0 ? <Empty>No upcoming slots.</Empty> : (
        <ul className="divide-y rounded-xl border bg-card">
          {[...byDay].map(([day, slots]) => (
            <li key={day} className="flex flex-wrap items-center gap-2 p-3 text-sm">
              <span className="w-32 font-medium">{day}</span>
              {slots.map((s) => {
                const time = new Date(s.starts_at).toLocaleTimeString([], { timeStyle: "short" });
                return s.booked ? <span key={s.id} className="rounded-full border border-primary bg-primary-soft px-3 py-1">{time} · booked</span>
                  : <span key={s.id} className="inline-flex items-center gap-1 rounded-full border pl-3">{time}{s.elsewhere && <span className="text-muted-foreground"> · busy in Google</span>}
                    <button type="button" disabled={busy} aria-label={`Remove slot ${fmt(s.starts_at)}`} className="grid h-8 w-8 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50" onClick={() => void remove(s.id)}><X className="h-4 w-4" /></button></span>;
              })}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
const RESULT: Record<string, string> = { connected: "Your Google Calendar is connected. Sessions appear there within a few minutes.", partial: "Google needs both boxes ticked. Please connect again and leave them on.", failed: "Google Calendar was not connected. Please try again." };
function GoogleCalendar() {
  const [params] = useSearchParams();
  const { data, reload } = useFetch<Schemas["CalendarOut"]>("/therapists/me/calendar");
  const [error, setError] = useState<unknown>(null);
  if (!data || (!data.available && !data.connected)) return null;
  const connect = <Button asChild><a href="/api/therapists/me/calendar/google">{data.broken ? "Connect again" : "Connect Google Calendar"}</a></Button>;
  return (
    <Card><CardHeader><CardTitle>Google Calendar</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      {RESULT[params.get("calendar") ?? ""] && <p role="status" className="rounded-xl bg-primary-soft p-3">{RESULT[params.get("calendar") ?? ""]}</p>}
      <p className="text-muted-foreground">Your sessions appear in a calendar called Saarthi, without client names. Times when you are busy in Google are not offered to clients. We never see what your events are. Changes take up to five minutes.</p>
      {data.broken && <p className="font-medium">Google stopped accepting the connection. Until you connect again, clients can book times when you are busy in Google.</p>}
      {data.connected && !data.broken && <p>{data.synced_at ? `Last updated ${fmt(data.synced_at)}.` : "Connected. The first update is on its way."}</p>}
      {error != null && <ErrorMsg error={error} />}
      <div className="flex flex-wrap gap-2">{data.available && (!data.connected || data.broken) && connect}{data.connected && <ConfirmButton label="Disconnect" question="Disconnect Google Calendar? Clients can then book times when you are busy in Google." yes="Yes, disconnect" no="Keep it" onConfirm={() => api("/therapists/me/calendar", { method: "DELETE" }).then(reload).catch(setError)} />}</div>
    </CardContent></Card>
  );
}
function Waiting() {
  const { data } = useFetch<Schemas["WaitingOut"]>("/therapists/me/waitlist");
  if (!data?.items.length) return null;
  return (
    <Card><CardHeader><CardTitle>Waitlist ({data.items.length})</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
      <p className="text-muted-foreground">They are told within minutes when a time that suits them opens up.</p>
      <ul className="divide-y">{data.items.map((w, i) => <li key={i} className="py-2"><span className="font-medium">{w.name}</span> · {w.days.length ? w.days.map((d) => dayName(d)).join(", ") : "any day"} · {w.parts.length ? w.parts.join(", ") : "any time"}<span className="text-muted-foreground"> · since {new Date(w.since).toLocaleDateString([], { dateStyle: "medium" })}</span></li>)}</ul>
    </CardContent></Card>
  );
}
export default function Availability() { return <Shell><Body /></Shell>; }
