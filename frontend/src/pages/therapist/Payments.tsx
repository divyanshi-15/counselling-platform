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
import { useFetch } from "@/lib/useFetch";
import { Shell, type Schemas } from "./common";

type Inv = Schemas["InvoiceOut"];
const LABEL = { due: "not paid", reported: "client says paid", paid: "paid", void: "cancelled" };
const day = (iso: string) => new Date(iso).toLocaleDateString([], { dateStyle: "medium" });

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
    </li>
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
    ["Settled", data.items.filter((i) => i.status === "paid" || i.status === "void")]];
  return (
    <div className="space-y-6"><PageHeader title="Payments" />
      <p className="text-sm text-muted-foreground">Clients pay the practice directly. Send an invoice from a client's page. Your practice owner sets the UPI ID and tax details.</p>
      {data.items.length === 0 && <Empty>No invoices yet.</Empty>}
      {groups.filter(([, items]) => items.length).map(([title, items]) => <Card key={title}><CardHeader><CardTitle>{title}</CardTitle></CardHeader><CardContent><ul className="space-y-2">{items.map((i) => <Row key={i.id} i={i} onDone={reload} showClient />)}</ul></CardContent></Card>)}
    </div>
  );
}
export default function Payments() { return <Shell><Body /></Shell>; }
