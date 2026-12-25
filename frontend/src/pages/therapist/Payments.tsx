import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { newKey, rupees } from "@/lib/money";
import { dayText } from "@/lib/utils";
import { useFetch } from "@/lib/useFetch";
import { Shell, type Schemas } from "./common";

type Inv = Schemas["InvoiceOut"];
const LABEL = { due: "not paid", reported: "client says paid", paid: "paid", void: "cancelled", refunded: "refunded" };
const day = (iso: string) => dayText(iso, document.documentElement.lang);

function Row({ i, onDone, showClient }: { i: Inv; onDone: () => void; showClient: boolean }) {
  const [method, setMethod] = useState("upi");
  const [error, setError] = useState<unknown>(null);
  const open = i.status === "due" || i.status === "reported";
  return (
    <li className="space-y-2 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span><span className="font-medium">{rupees(i.total)}</span> · {i.description}<span className="block text-muted-foreground">{i.number} · {showClient && <><Link className="underline" to={`/therapist/clients/${i.client_id}`}>{i.client || `Client #${i.client_id}`}</Link> · </>}{day(i.created_at)}{i.due_on ? ` · due ${day(i.due_on)}` : ""}</span></span>
        <Badge className={i.status === "reported" ? "border-amber-400 text-amber-800" : i.status === "paid" ? "border-emerald-400 text-emerald-800" : ""}>{LABEL[i.status]}</Badge>
      </div>
      {i.reference && <p>Reference {i.reference}{i.status === "reported" ? ". Check that the money has arrived before you confirm." : ""}</p>}
      {error != null && <ErrorMsg error={error} />}
      {open && <div className="flex flex-wrap items-center gap-2">
        <select aria-label={`How ${i.number} was paid`} className="h-10 rounded-md border bg-background px-3" value={method} onChange={(e) => setMethod(e.target.value)}><option value="upi">UPI</option><option value="cash">Cash</option><option value="bank">Bank transfer</option><option value="card">Card</option><option value="other">Other</option></select>
        <Button onClick={() => { setError(null); api(`/invoices/${i.id}/confirm`, { method: "POST", json: { method } }).then(onDone).catch(setError); }}>Payment received</Button>
        <ConfirmButton label="Cancel invoice" question="Cancel this invoice?" yes="Yes, cancel it" no="Keep it" onConfirm={() => api(`/invoices/${i.id}/void`, { method: "POST" }).then(onDone)} />
      </div>}
      {i.refunded > 0 && <p className="text-muted-foreground">{rupees(i.refunded)} refunded</p>}
      {i.refund_unclear ? (
        <div className="space-y-2 rounded-md bg-primary-soft p-3"><p>Razorpay did not answer when a refund was sent. Look at this payment in your Razorpay dashboard. Was it refunded?</p>
          <div className="flex gap-2">{[true, false].map((went) => <Button key={String(went)} variant="outline" onClick={() => { setError(null); api(`/invoices/${i.id}/refund/resolve`, { method: "POST", json: { went_through: went } }).then(onDone).catch(setError); }}>{went ? "Yes, it was refunded" : "No, it was not"}</Button>)}</div></div>
      ) : i.status === "paid" && <Refund i={i} onDone={onDone} />}
    </li>
  );
}

function Refund({ i, onDone }: { i: Inv; onDone: () => void }) {
  const online = i.method === "online";
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState(String((i.total - i.refunded) / 100));
  const [method, setMethod] = useState(online ? "online" : "upi");
  const [sessions, setSessions] = useState(String(i.package_left ?? 0));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const key = useRef("");
  if (!open) return <Button variant="ghost" onClick={() => setOpen(true)}>Refund</Button>;
  async function send(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null); key.current ||= newKey();
    try { await api(`/invoices/${i.id}/refund`, { method: "POST", json: { amount, method, key: key.current, ...(i.package_left ? { sessions: Number(sessions) } : {}) } }); key.current = ""; setOpen(false); onDone(); }
    catch (err) { setError(err); onDone(); } finally { setBusy(false); }
  }
  return (
    <form className="space-y-2" onSubmit={(e) => void send(e)}><div className="flex flex-wrap items-end gap-2">
      <div className="space-y-1"><Label htmlFor={`rf-${i.id}`}>Refund (₹)</Label><Input id={`rf-${i.id}`} className="w-32" type="number" min="0.01" step="0.01" max={(i.total - i.refunded) / 100} required value={amount} onChange={(e) => { setAmount(e.target.value); key.current = ""; }} /></div>
      {!!i.package_left && <div className="space-y-1"><Label htmlFor={`rs-${i.id}`}>Unused sessions taken back</Label><Input id={`rs-${i.id}`} className="w-24" type="number" min={0} max={i.package_left} required value={sessions} onChange={(e) => { setSessions(e.target.value); key.current = ""; }} /></div>}
      <select aria-label="How the refund is made" className="h-10 rounded-md border bg-background px-3" value={method} onChange={(e) => { setMethod(e.target.value); key.current = ""; }}>
        {online && <option value="online">Send it back through Razorpay</option>}<option value="upi">I sent it by UPI</option><option value="cash">I gave it in cash</option><option value="bank">I sent it by bank transfer</option><option value="other">I gave it back another way</option></select>
      <Button disabled={busy}>{method === "online" ? "Send refund" : "Record refund"}</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>Close</Button></div>
      {error != null && <ErrorMsg error={error} />}</form>
  );
}

function PackageOffers() {
  const { data, error, reload } = useFetch<Schemas["PackagesOut"]>("/therapists/me/packages");
  const [f, setF] = useState({ title: "", sessions: "4", price: "", valid_days: "180" });
  const [failed, setFailed] = useState<unknown>(null);
  const field = (k: keyof typeof f, label: string, extra: object = {}) => <div className="space-y-1"><Label htmlFor={`pk-${k}`}>{label}</Label><Input id={`pk-${k}`} required value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} /></div>;
  async function add(e: React.FormEvent) {
    e.preventDefault(); setFailed(null);
    try { await api("/therapists/me/packages", { method: "POST", json: { title: f.title, sessions: Number(f.sessions), price: f.price, valid_days: Number(f.valid_days) } }); setF({ ...f, title: "", price: "" }); reload(); } catch (err) { setFailed(err); }
  }
  return (
    <Card><CardHeader><CardTitle>Session packages</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      <p className="text-muted-foreground">Several sessions at one price, shown on your public profile. Once a client has paid, each booking uses one session instead of being invoiced.</p>
      {error != null && <ErrorMsg error={error} />}
      {!!data?.items.length && <ul className="space-y-2">{data.items.map((p) => <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"><span><span className="font-medium">{p.title}</span> · {p.sessions} sessions · {rupees(p.price)} · valid {p.valid_days} days</span>
        <ConfirmButton label="Withdraw" question="Stop offering this? Packages already bought stay valid." yes="Yes, withdraw it" no="Keep it" onConfirm={() => api(`/therapists/me/packages/${p.id}`, { method: "DELETE" }).then(reload)} /></li>)}</ul>}
      <form className="grid items-end gap-3 sm:grid-cols-[1fr_6rem_8rem_7rem_auto]" onSubmit={(e) => void add(e)}>
        {field("title", "Name", { maxLength: 100, placeholder: "Four sessions" })}{field("sessions", "Sessions", { type: "number", min: 2, max: 50 })}{field("price", "Price (₹)", { type: "number", min: 1, max: 200000, step: "0.01" })}{field("valid_days", "Valid (days)", { type: "number", min: 30, max: 730 })}
        <Button>Add package</Button></form>
      {failed != null && <ErrorMsg error={failed} />}
    </CardContent></Card>
  );
}

/** Invoices for one client, with the form to send a new one. */
export function ClientInvoices({ clientId }: { clientId: string }) {
  const { data, error, reload } = useFetch<Schemas["InvoicesOut"]>("/therapists/me/invoices", { client_id: clientId });
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("Session");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  const key = useRef("");
  async function send(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setFailed(null); key.current ||= newKey();
    try { await api(`/clients/${clientId}/invoices`, { method: "POST", json: { amount, description, due_on: due || null, key: key.current } }); key.current = ""; setAmount(""); reload(); }
    catch (err) { setFailed(err); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-4 text-sm">
      <form onSubmit={(e) => void send(e)} className="grid items-end gap-3 sm:grid-cols-[7rem_1fr_auto_auto]">
        <div className="space-y-1"><Label htmlFor="inv-amount">Amount (₹)</Label><Input id="inv-amount" type="number" min="1" max="200000" step="0.01" required value={amount} onChange={(e) => { setAmount(e.target.value); key.current = ""; }} /></div>
        <div className="space-y-1"><Label htmlFor="inv-for">For</Label><Input id="inv-for" required maxLength={200} value={description} onChange={(e) => { setDescription(e.target.value); key.current = ""; }} /></div>
        <div className="space-y-1"><Label htmlFor="inv-due">Due (optional)</Label><Input id="inv-due" type="date" value={due} onChange={(e) => { setDue(e.target.value); key.current = ""; }} /></div>
        <Button disabled={busy}>Send invoice</Button>
      </form>
      {failed != null && <ErrorMsg error={failed} />}
      {error != null ? <ErrorMsg error={error} /> : !data ? <Loading /> : data.items.length === 0 ? <Empty>No invoices yet.</Empty> : <ul className="space-y-2">{data.items.map((i) => <Row key={i.id} i={i} onDone={reload} showClient={false} />)}</ul>}
    </div>
  );
}

function Body() {
  const { data, error, reload } = useFetch<Schemas["InvoicesOut"]>("/therapists/me/invoices");
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const groups: [string, Inv[]][] = [["To confirm", data.items.filter((i) => i.status === "reported")], ["Waiting for payment", data.items.filter((i) => i.status === "due")],
    ["Settled", data.items.filter((i) => ["paid", "void", "refunded"].includes(i.status))]];
  return (
    <div className="space-y-6"><PageHeader title="Payments" />
      <p className="text-sm text-muted-foreground">Clients pay the practice directly. Send an invoice from a client's page. Your practice owner sets the UPI ID and tax details.</p>
      {data.items.length === 0 && <Empty>No invoices yet.</Empty>}
      {groups.filter(([, items]) => items.length).map(([title, items]) => <Card key={title}><CardHeader><CardTitle>{title}</CardTitle></CardHeader><CardContent><ul className="space-y-2">{items.map((i) => <Row key={i.id} i={i} onDone={reload} showClient />)}</ul></CardContent></Card>)}
      <PackageOffers />
    </div>
  );
}
export default function Payments() { return <Shell><Body /></Shell>; }
