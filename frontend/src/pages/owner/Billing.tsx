import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";

type Details = Schemas["BillingDetails-Output"];
const LABEL = { due: "not paid", reported: "to confirm", paid: "paid", void: "cancelled" };

function Form({ id, start }: { id: number; start: Details }) {
  const [d, setD] = useState(start);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const set = (k: keyof Details, v: string | boolean) => { setD({ ...d, [k]: v }); setSaved(false); };
  const field = (k: "legal_name" | "upi_id" | "gstin" | "tax_percent", label: string, extra: object = {}) => (
    <div className="space-y-1"><Label htmlFor={`${k}-${id}`}>{label}</Label><Input id={`${k}-${id}`} value={d[k]} onChange={(e) => set(k, e.target.value)} {...extra} /></div>);
  return (
    <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); setError(null); api<Details>(`/owner/practices/${id}/billing`, { method: "PUT", json: { ...d, tax_percent: d.tax_percent || "0" } }).then((r) => { setD(r); setSaved(true); }).catch(setError); }}>
      <div className="grid gap-3 sm:grid-cols-2">{field("legal_name", "Name on invoices", { maxLength: 120 })}{field("upi_id", "UPI ID clients pay to", { placeholder: "practice@bank", autoComplete: "off" })}
        {field("gstin", "GSTIN (only if registered)")}{field("tax_percent", "GST %", { type: "number", min: 0, max: 28, step: "0.01" })}</div>
      <div className="space-y-1"><Label htmlFor={`addr-${id}`}>Address on invoices</Label><Textarea id={`addr-${id}`} rows={2} maxLength={300} value={d.address} onChange={(e) => set("address", e.target.value)} /></div>
      <label className="flex items-center gap-2"><input type="checkbox" checked={d.invoice_on_booking} onChange={(e) => set("invoice_on_booking", e.target.checked)} />Send an invoice for the therapist's fee as soon as a session is booked</label>
      <p className="text-muted-foreground">Ask your accountant whether GST applies to your services. Check the UPI ID carefully: payments go straight to it.</p>
      {error != null && <ErrorMsg error={error} />}{saved && <p role="status">Saved.</p>}
      <Button>Save payment details</Button>
    </form>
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
      {form && <Form id={practice.id} start={details.data} />}
      {d.items.length === 0 ? <Empty>No invoices yet.</Empty> : (
        <div className="max-h-80 overflow-auto"><table className="w-full text-left text-sm"><thead><tr className="text-muted-foreground"><th className="py-2 pr-3">Number</th><th className="pr-3">Therapist</th><th className="pr-3">Amount</th><th className="pr-3">Status</th><th>Reference</th></tr></thead>
          <tbody>{d.items.map((i) => <tr key={i.number} className="border-t"><td className="py-2 pr-3">{i.number}</td><td className="pr-3">{i.therapist}</td><td className="pr-3">{rupees(i.total)}</td><td className="pr-3"><Badge>{LABEL[i.status]}</Badge></td><td>{i.reference ?? ""}</td></tr>)}</tbody></table></div>)}
      <p className="text-xs text-muted-foreground">Client names and what a session was for are not shown to practice owners.</p>
    </CardContent></Card>
  );
}
