import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";

type Details = Schemas["BillingDetails-Output"];
const LABEL = { due: "not paid", reported: "to confirm", paid: "paid", void: "cancelled", refunded: "refunded" };

function Form({ id, start }: { id: number; start: Details }) {
  const [d, setD] = useState(start);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const set = (k: keyof Details, v: string | boolean | number) => { setD({ ...d, [k]: v }); setSaved(false); };
  const field = (k: "legal_name" | "upi_id" | "gstin" | "tax_percent", label: string, extra: object = {}) => (
    <div className="space-y-1"><Label htmlFor={`${k}-${id}`}>{label}</Label><Input id={`${k}-${id}`} value={d[k]} onChange={(e) => set(k, e.target.value)} {...extra} /></div>);
  return (
    <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); setError(null); api<Details>(`/owner/practices/${id}/billing`, { method: "PUT", json: { ...d, tax_percent: d.tax_percent || "0" } }).then((r) => { setD(r); setSaved(true); }).catch(setError); }}>
      <div className="grid gap-3 sm:grid-cols-2">{field("legal_name", "Name on invoices", { maxLength: 120 })}{field("upi_id", "UPI ID clients pay to", { placeholder: "practice@bank", autoComplete: "off" })}
        {field("gstin", "GSTIN (only if registered)")}{field("tax_percent", "GST %", { type: "number", min: 0, max: 28, step: "0.01" })}</div>
      <div className="space-y-1"><Label htmlFor={`addr-${id}`}>Address on invoices</Label><Textarea id={`addr-${id}`} rows={2} maxLength={300} value={d.address} onChange={(e) => set("address", e.target.value)} /></div>
      <div className="space-y-1"><Label htmlFor={`bank-${id}`}>Bank details for companies (account name, number and IFSC)</Label><Textarea id={`bank-${id}`} rows={2} maxLength={300} value={d.bank_details} onChange={(e) => set("bank_details", e.target.value)} /><p className="text-muted-foreground">Shown only on invoices to companies.</p></div>
      <label className="flex items-center gap-2"><input type="checkbox" checked={d.invoice_on_booking} onChange={(e) => set("invoice_on_booking", e.target.checked)} />Send an invoice for the therapist's fee as soon as a session is booked</label>
      <div className="space-y-1"><Label htmlFor={`late-${id}`}>Late cancellation fee (% of the session fee)</Label><Input id={`late-${id}`} className="w-32" type="number" min={0} max={100} value={d.late_cancel_percent} onChange={(e) => set("late_cancel_percent", Number(e.target.value))} />
        <p className="text-muted-foreground">Clients see the fee and agree to it before they cancel late. With 0, they have to ask the therapist instead.</p></div>
      <p className="text-muted-foreground">Ask your accountant whether GST applies to your services. Check the UPI ID carefully: payments go straight to it.</p>
      {error != null && <ErrorMsg error={error} />}{saved && <p role="status">Saved.</p>}
      <Button>Save payment details</Button>
    </form>
  );
}

function Razorpay({ id }: { id: number }) {
  const { data, reload } = useFetch<Schemas["GatewayOut"]>(`/owner/practices/${id}/gateway`);
  const empty = { key_id: "", key_secret: "", webhook_secret: "" };
  const [f, setF] = useState(empty);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!data) return null;
  const field = (k: keyof typeof empty, label: string, type = "password") => <div className="space-y-1"><Label htmlFor={`rz-${k}-${id}`}>{label}</Label><Input id={`rz-${k}-${id}`} type={type} autoComplete="off" required value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></div>;
  async function connect(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/owner/practices/${id}/gateway`, { method: "PUT", json: f }); setF(empty); reload(); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <section className="space-y-3 border-t pt-4 text-sm"><h3 className="font-semibold">Card, UPI and netbanking payments</h3>
      <p className="text-muted-foreground">Clients pay on Razorpay's own page and the money goes to your Razorpay account. Razorpay sees the amount and invoice number, not the client's name.</p>
      {data.connected ? (
        <div className="flex flex-wrap items-center gap-3"><span>Connected (key ending {data.key_ending}{data.live ? "" : ", test mode"})</span>
          <ConfirmButton label="Disconnect" question="Stop online payments? Refunds through Razorpay will also stop working here." yes="Yes, disconnect" no="Keep it" onConfirm={() => api(`/owner/practices/${id}/gateway`, { method: "DELETE" }).then(reload)} /></div>
      ) : (
        <form className="space-y-3" onSubmit={(e) => void connect(e)}><div className="grid gap-3 sm:grid-cols-3">{field("key_id", "Key ID", "text")}{field("key_secret", "Key secret")}{field("webhook_secret", "Webhook secret")}</div>
          <p className="text-muted-foreground">In Razorpay, add a webhook for the event payment_link.paid with this address: <span className="break-all font-medium">{data.webhook_url}</span></p>
          <Button disabled={busy}>Connect Razorpay</Button></form>)}
      {error != null && <ErrorMsg error={error} />}
    </section>
  );
}

export function Billing({ practice }: { practice: Schemas["PracticeItemOut"] }) {
  const details = useFetch<Details>(`/owner/practices/${practice.id}/billing`);
  const inv = useFetch<Schemas["OwnerInvoicesOut"]>(`/owner/practices/${practice.id}/invoices`);
  const [form, setForm] = useState(false);
  if (details.error != null || inv.error != null) return <ErrorMsg error={details.error ?? inv.error} />;
  if (!details.data || !inv.data) return <Loading />;
  const d = inv.data;
  return (
    <Card><CardHeader><CardTitle>{practice.name}</CardTitle></CardHeader><CardContent className="space-y-4">
      <dl className="grid gap-3 text-sm sm:grid-cols-3">{[["Received this month", rupees(d.received_this_month)], ["Still owed", rupees(d.outstanding)], ["Waiting for a therapist to confirm", d.to_confirm]].map(([k, v]) => <div key={k} className="rounded-lg border p-3"><dt className="text-muted-foreground">{k}</dt><dd className="text-xl font-semibold">{v}</dd></div>)}</dl>
      {!details.data.upi_id && <p className="rounded-md bg-primary-soft p-3 text-sm">Add your UPI ID so clients can pay from their invoice.</p>}
      <Button variant="outline" aria-expanded={form} onClick={() => setForm(!form)}>{form ? "Close" : "Payment details"}</Button>
      {form && <><Form id={practice.id} start={details.data} /><Razorpay id={practice.id} /></>}
      {d.items.length === 0 ? <Empty>No invoices yet.</Empty> : (
        <div className="max-h-80 overflow-auto"><table className="w-full text-left text-sm"><thead><tr className="text-muted-foreground"><th className="py-2 pr-3">Number</th><th className="pr-3">Therapist</th><th className="pr-3">Amount</th><th className="pr-3">Status</th><th>Reference</th></tr></thead>
          <tbody>{d.items.map((i) => <tr key={i.number} className="border-t"><td className="py-2 pr-3">{i.number}</td><td className="pr-3">{i.therapist}</td><td className="pr-3">{rupees(i.total)}</td><td className="pr-3"><Badge>{LABEL[i.status]}</Badge></td><td>{i.reference ?? ""}</td></tr>)}</tbody></table></div>)}
      <p className="text-xs text-muted-foreground">Client names and what a session was for are not shown to practice owners.</p>
    </CardContent></Card>
  );
}
