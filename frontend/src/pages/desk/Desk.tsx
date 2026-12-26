import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Navigate, useNavigate } from "react-router-dom";
import { ConfirmButton } from "@/components/ConfirmButton";
import { LoginRedirect } from "@/components/LoginRedirect";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fragmentToken } from "@/lib/invite";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { dayText, timeText } from "@/lib/utils";
import type { Schemas } from "../client/common";

type Session = Schemas["DeskSession"];
type Slot = Schemas["DeskSlot"];
const INDIA = "Asia/Kolkata";  // the desk is in the building, so its day is the Indian one wherever the browser is
const today = () => new Date().toLocaleDateString("en-CA", { timeZone: INDIA });
const shift = (day: string, by: number) => { const d = new Date(`${day}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + by); return d.toISOString().slice(0, 10); };
const clock = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { timeZone: INDIA, timeStyle: "short" });
const select = "h-10 w-full rounded-md border bg-background px-3 text-sm";
const MONEY: Record<Session["money"], string> = { paid: "paid", due: "to pay", reported: "client says paid", refunded: "refunded", covered: "paid by package or company", none: "no invoice" };
const METHODS: [Schemas["ConfirmIn"]["method"], string][] = [["cash", "Cash"], ["upi", "UPI"], ["card", "Card"], ["bank", "Bank transfer"], ["other", "Other"]];

function RequireDesk({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <Loading />;
  if (!user) return <LoginRedirect />;
  if (user.role !== "front_desk") return <Navigate to="/" replace />;
  return <div className="space-y-5">{children}</div>;
}

/** Open times of one therapist, a day at a time. */
function Times({ therapistId, busy, label, onPick }: { therapistId: number; busy: boolean; label: string; onPick: (s: Slot) => void }) {
  const { data, error, loading } = useFetch<Schemas["DeskSlots"]>("/desk/openings", { therapist_id: therapistId });
  const [picked, setPicked] = useState<number | null>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (loading || !data) return <Loading />;
  if (!data.items.length) return <Empty>No open times. The therapist can add some under Availability.</Empty>;
  const days = new Map<string, Slot[]>();
  data.items.forEach((s) => { const d = new Date(s.starts_at).toLocaleDateString("en-CA", { timeZone: INDIA }); days.set(d, [...(days.get(d) ?? []), s]); });
  const chosen = data.items.find((s) => s.id === picked);
  return (
    <div className="space-y-3"><div className="max-h-72 space-y-3 overflow-y-auto pr-1">{[...days].map(([d, slots]) => (
      <fieldset key={d}><legend className="mb-1 text-sm font-medium">{new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" })}</legend><div className="flex flex-wrap gap-2">{slots.map((s) => (
        <label key={s.id} className="cursor-pointer rounded-full border px-3 py-1.5 text-sm has-[:checked]:border-primary has-[:checked]:bg-primary-soft has-[:focus-visible]:ring-2"><input type="radio" name={`time-${therapistId}`} className="sr-only" checked={picked === s.id} onChange={() => setPicked(s.id)} />{clock(s.starts_at)}</label>))}</div></fieldset>))}</div>
      <Button type="button" disabled={!chosen || busy} onClick={() => chosen && onPick(chosen)}>{label}</Button></div>
  );
}

function TakePayment({ id, amount, reported, onDone }: { id: number; amount: number; reported?: string | null; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [method, setMethod] = useState<string>(reported ? "upi" : "cash");
  const [reference, setReference] = useState(reported ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function go(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/desk/invoices/${id}/paid`, { method: "POST", json: { method, reference: reference || null } }); setOpen(false); onDone(); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  if (!open) return <Button variant="outline" onClick={() => setOpen(true)}>Record payment</Button>;
  return (
    <form className="w-full space-y-3 rounded-xl border p-3" onSubmit={(e) => void go(e)}>
      <p className="font-medium">{rupees(amount)} received</p>
      <div className="grid gap-3 sm:grid-cols-2"><div className="space-y-1"><Label htmlFor={`m-${id}`}>How</Label><select id={`m-${id}`} className={select} value={method} onChange={(e) => setMethod(e.target.value)}>{METHODS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></div>
        <div className="space-y-1"><Label htmlFor={`r-${id}`}>Transaction number (optional)</Label><Input id={`r-${id}`} maxLength={40} pattern="[A-Za-z0-9/\-]*" title="Letters, numbers, - and /" value={reference} onChange={(e) => setReference(e.target.value)} /></div></div>
      {error != null && <ErrorMsg error={error} />}
      <div className="flex gap-2"><Button disabled={busy}>The money is here</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>Not yet</Button></div>
    </form>
  );
}

function Row({ s, reload }: { s: Session; reload: () => void }) {
  const [moving, setMoving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function move(slot: Slot) {
    setBusy(true); setError(null);
    try { await api(`/desk/bookings/${s.id}/move`, { method: "POST", json: { availability_slot_id: slot.id } }); setMoving(false); reload(); } catch (e) { setError(e); } finally { setBusy(false); }
  }
  const off = s.status === "cancelled";
  return (
    <li className="space-y-3 rounded-xl border bg-card p-4 text-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1"><span className={`text-base font-semibold ${off ? "line-through" : ""}`}>{clock(s.starts_at)}</span><span className="font-medium">{s.client}</span><span className="text-muted-foreground">with {s.therapist}</span>
        <span className="ml-auto flex gap-2">{off ? <Badge>cancelled</Badge> : <Badge className={s.money === "due" || s.money === "reported" ? "border-amber-400 text-amber-800" : ""}>{s.amount != null && `${rupees(s.amount)} `}{MONEY[s.money]}</Badge>}</span></div>
      {!off && <div className="flex flex-wrap gap-2">
        {s.invoice_id != null && (s.money === "due" || s.money === "reported") && <TakePayment id={s.invoice_id} amount={s.amount ?? 0} onDone={reload} />}
        {s.can_change && <><Button variant="outline" aria-expanded={moving} onClick={() => setMoving(!moving)}>{moving ? "Keep this time" : "Move"}</Button>
          <ConfirmButton label="Cancel session" question={`Cancel ${s.client}'s session? Both people are told, no late fee is charged, and the time opens for others.`} yes="Yes, cancel it" no="Keep it" onConfirm={() => api(`/desk/bookings/${s.id}/cancel`, { method: "POST" }).then(reload)} /></>}</div>}
      {moving && <Times therapistId={s.therapist_id} busy={busy} label="Move to this time" onPick={(t) => void move(t)} />}
      {error != null && <ErrorMsg error={error} />}
    </li>
  );
}

function Day() {
  const [day, setDay] = useState(today);
  const [who, setWho] = useState(0);
  const { data, error, reload } = useFetch<Schemas["DeskDay"]>("/desk/day", { day });
  const list = data?.sessions.filter((s) => !who || s.therapist_id === who) ?? [];
  return (<>
    <PageHeader title={data?.practice ?? "Front desk"} subtitle="Who is coming, and what is still to be paid." />
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex items-end gap-1"><Button variant="outline" aria-label="The day before" onClick={() => setDay(shift(day, -1))}><ChevronLeft className="h-4 w-4" /></Button>
        <div className="space-y-1"><Label htmlFor="day">Day</Label><Input id="day" type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} /></div>
        <Button variant="outline" aria-label="The day after" onClick={() => setDay(shift(day, 1))}><ChevronRight className="h-4 w-4" /></Button></div>
      {day !== today() && <Button variant="ghost" onClick={() => setDay(today())}>Today</Button>}
      {data && data.therapists.length > 1 && <div className="space-y-1"><Label htmlFor="who">Therapist</Label><select id="who" className={select} value={who} onChange={(e) => setWho(Number(e.target.value))}><option value={0}>Everyone</option>{data.therapists.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></div>}
    </div>
    {error != null ? <ErrorMsg error={error} /> : !data ? <Loading /> : list.length === 0 ? <Empty>No sessions on {dayText(day)}.</Empty> : <ul className="space-y-3">{list.map((s) => <Row key={s.id} s={s} reload={reload} />)}</ul>}
  </>);
}

function Booking() {
  const day = useFetch<Schemas["DeskDay"]>("/desk/day");
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [client, setClient] = useState<Schemas["DeskClient"] | null>(null);
  const [therapist, setTherapist] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState("");
  const [copied, setCopied] = useState(false);
  useEffect(() => { const t = window.setTimeout(() => setTerm(q.trim()), 250); return () => clearTimeout(t); }, [q]);
  const found = useFetch<Schemas["DeskClients"]>("/desk/clients", { q: term || "-" });
  async function book(s: Slot) {
    setBusy(true); setError(null);
    try { await api("/desk/bookings", { method: "POST", json: { client_id: client!.id, availability_slot_id: s.id } }); setDone(`${client!.name} is booked for ${timeText(s.starts_at)}. Both people have been told.`); setClient(null); setTherapist(0); setQ(""); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  return (<>
    <PageHeader title="Book a session" subtitle="For somebody who has been here before." />
    {done && <p role="status" className="rounded-xl bg-primary-soft p-3 text-sm">{done}</p>}
    <Card><CardHeader><CardTitle>1. Who is it for?</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      {client ? <p className="flex flex-wrap items-center gap-3"><span className="font-medium">{client.name}</span><span className="text-muted-foreground">{client.email}</span><Button variant="ghost" onClick={() => setClient(null)}>Someone else</Button></p> : <>
        <div className="space-y-1"><Label htmlFor="q">Name or email</Label><Input id="q" type="search" autoComplete="off" value={q} onChange={(e) => { setQ(e.target.value); setDone(""); }} /></div>
        {found.error != null && <ErrorMsg error={found.error} />}
        {term.length >= 2 && !found.loading && found.data && (found.data.items.length ? <ul className="space-y-2">{found.data.items.map((c) => <li key={c.id}><button type="button" className="w-full rounded-lg border p-3 text-left hover:bg-muted" onClick={() => setClient(c)}><span className="font-medium">{c.name}</span> <span className="text-muted-foreground">{c.email}</span></button></li>)}</ul> : <p>Nobody by that name has had a session here.</p>)}</>}
    </CardContent></Card>
    {client && <Card><CardHeader><CardTitle>2. With whom, and when?</CardTitle></CardHeader><CardContent className="space-y-4">
      <div className="space-y-1"><Label htmlFor="t">Therapist</Label><select id="t" className={select} value={therapist} onChange={(e) => setTherapist(Number(e.target.value))}><option value={0}>Choose</option>{day.data?.therapists.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></div>
      {therapist > 0 && <Times key={therapist} therapistId={therapist} busy={busy} label="Book this time" onPick={(s) => void book(s)} />}{error != null && <ErrorMsg error={error} />}</CardContent></Card>}
    {day.data && <Card><CardHeader><CardTitle>Somebody new?</CardTitle></CardHeader><CardContent className="space-y-3 text-sm"><p>New clients choose their first time themselves, so they agree to the terms and see the crisis numbers. Send them this page:</p><p className="break-all font-medium">{day.data.practice_link}</p>
      <Button variant="outline" onClick={() => void navigator.clipboard.writeText(day.data!.practice_link).then(() => setCopied(true))}>{copied ? "Copied" : "Copy link"}</Button></CardContent></Card>}
  </>);
}

function Payments() {
  const [show, setShow] = useState("open");
  const { data, error, reload } = useFetch<Schemas["DeskInvoices"]>("/desk/invoices", { show });
  return (<>
    <PageHeader title="Payments" subtitle="Record what is paid at the desk. The client gets a receipt in Saarthi." />
    <div className="flex gap-2" role="group" aria-label="Show">{[["open", "To be paid"], ["all", "All"]].map(([k, t]) => <Button key={k} variant={show === k ? "default" : "outline"} aria-pressed={show === k} onClick={() => setShow(k)}>{t}</Button>)}</div>
    {error != null ? <ErrorMsg error={error} /> : !data ? <Loading /> : data.items.length === 0 ? <Empty>{show === "open" ? "Nothing is waiting to be paid." : "No invoices yet."}</Empty> : <ul className="space-y-3">{data.items.map((i) => (
      <li key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-card p-4 text-sm"><span className="font-medium">{i.client}</span><span className="text-muted-foreground">{i.number} · {i.therapist}{i.due_on ? ` · due ${dayText(i.due_on)}` : ""}</span>
        <span className="ml-auto font-semibold">{rupees(i.total)}</span><Badge>{MONEY[i.status as Session["money"]] ?? "cancelled"}</Badge>
        {i.status === "reported" && <p className="w-full">The client says it is paid{i.reference ? `, transaction ${i.reference}` : ""}. Check that the money arrived.</p>}
        {(i.status === "due" || i.status === "reported") && <TakePayment id={i.id} amount={i.total} reported={i.status === "reported" ? i.reference : null} onDone={reload} />}</li>))}</ul>}
  </>);
}

export const DeskToday = () => <RequireDesk><Day /></RequireDesk>;
export const DeskBook = () => <RequireDesk><Booking /></RequireDesk>;
export const DeskPayments = () => <RequireDesk><Payments /></RequireDesk>;

/** Opened from the owner's invitation. */
export function DeskJoin() {
  const nav = useNavigate();
  const { setUser } = useAuth();
  const [token] = useState(() => fragmentToken("front-desk"));
  const [about, setAbout] = useState<Schemas["DeskInvitation"] | null>(null);
  const [f, setF] = useState({ name: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(token ? null : new Error("This page needs the link the practice sent you."));
  useEffect(() => { if (token) api<Schemas["DeskInvitation"]>("/desk/invitation", { method: "POST", json: { token } }).then(setAbout).catch(setError); }, [token]);
  async function go(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { const r = await api<{ user: User }>("/desk/invitation/accept", { method: "POST", json: { token, ...f } }); sessionStorage.removeItem("token:front-desk"); setUser(r.user); nav("/desk", { replace: true }); } catch (err) { setError(err); setBusy(false); }
  }
  return (
    <div className="mx-auto max-w-lg"><Card><CardHeader><CardTitle className="text-xl">{about ? `Join the front desk at ${about.practice}` : "Front desk"}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {about && <form className="space-y-4" onSubmit={(e) => void go(e)}>
        <p>You will see who comes when and what is to be paid. You will not see notes, messages or anything else about a client's care. Please keep the names you see private.</p>
        <div className="space-y-1"><Label htmlFor="email">Email you log in with</Label><Input id="email" value={about.email} readOnly autoComplete="username" /></div>
        <div className="space-y-1"><Label htmlFor="name">Your name</Label><Input id="name" required maxLength={150} autoComplete="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
        <div className="space-y-1"><Label htmlFor="password">Choose a password (8 characters or more)</Label><Input id="password" type="password" required minLength={8} maxLength={200} autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></div>
        <Button disabled={busy}>Create my account</Button></form>}
      {error != null ? <ErrorMsg error={error} /> : !about && <Loading />}
    </CardContent></Card></div>
  );
}
