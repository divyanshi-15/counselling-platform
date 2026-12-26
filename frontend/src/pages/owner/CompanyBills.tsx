import { useState } from "react";
import { ConfirmButton } from "@/components/ConfirmButton";
import { ErrorMsg } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { dayText, monthRange } from "@/lib/utils";
import type { Schemas } from "../client/common";

type Bills = Schemas["ProgrammeBillingOut"];
type Bill = Schemas["ProgrammeInvoiceOut"];
const STATUS = { due: "not paid", reported: "company says paid", paid: "paid", void: "cancelled" };

function Row({ b, act }: { b: Bill; act: (path: string, json?: object) => Promise<void> }) {
  const [copied, setCopied] = useState(false);
  const [paying, setPaying] = useState(false);
  const [method, setMethod] = useState("bank");
  const [reference, setReference] = useState(b.reference ?? "");
  return (
    <li className="space-y-3 rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1"><span className="font-medium">{b.number}</span><span className="text-muted-foreground">{monthRange(b.first_month, b.last_month)} · {b.sessions} sessions{b.status === "due" ? ` · due ${dayText(b.due_on)}` : ""}</span><span className="ml-auto font-semibold">{rupees(b.total)}</span><Badge>{STATUS[b.status]}</Badge></div>
      {b.status === "reported" && <p>The company gave transaction {b.reference}. Check that the money arrived.</p>}
      {paying ? (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void act(`/owner/programme-invoices/${b.id}/paid`, { method, reference: reference || null }).then(() => setPaying(false)); }}>
          <div className="grid gap-3 sm:grid-cols-2"><div className="space-y-1"><Label htmlFor={`cm-${b.id}`}>How it was paid</Label><select id={`cm-${b.id}`} className="h-10 w-full rounded-md border bg-background px-3" value={method} onChange={(e) => setMethod(e.target.value)}>{[["bank", "Bank transfer"], ["upi", "UPI"], ["card", "Card"], ["cash", "Cash"], ["other", "Other"]].map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></div>
            <div className="space-y-1"><Label htmlFor={`cr-${b.id}`}>Transaction number (optional)</Label><Input id={`cr-${b.id}`} maxLength={40} pattern="[A-Za-z0-9\/\-]*" title="Letters, numbers, - and /" value={reference} onChange={(e) => setReference(e.target.value)} /></div></div>
          <div className="flex gap-2"><Button>The money is here</Button><Button type="button" variant="ghost" onClick={() => setPaying(false)}>Not yet</Button></div></form>
      ) : b.status !== "void" && <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={() => void navigator.clipboard.writeText(b.link).then(() => setCopied(true))}>{copied ? "Copied" : "Copy invoice link"}</Button><Button variant="ghost" asChild><a href={b.link} target="_blank" rel="noreferrer">Open</a></Button>
        {b.status !== "paid" && <Button variant="outline" onClick={() => setPaying(true)}>Record payment</Button>}
        {b.can_cancel && <ConfirmButton label="Cancel invoice" question={`Cancel invoice ${b.number}? Its months can then be billed again.`} yes="Yes, cancel it" no="Keep it" onConfirm={() => act(`/owner/programme-invoices/${b.id}/cancel`)} />}</div>}
    </li>
  );
}

export function CompanyBills({ id }: { id: number }) {
  const first = useFetch<Bills>(`/owner/programmes/${id}/invoices`);
  const [newer, setNewer] = useState<Bills | null>(null);
  const [form, setForm] = useState<{ address: string; gstin: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const d = newer ?? first.data;
  if (first.error != null) return <ErrorMsg error={first.error} />;
  if (!d) return null;
  async function act(path: string, json: object = {}) {
    setError(null); setBusy(true);
    try { setNewer(await api<Bills>(path, { method: "POST", json })); } catch (e) { setError(e); throw e; } finally { setBusy(false); }
  }
  return (
    <section className="space-y-3 border-t pt-3" aria-label="Invoices to the company"><h4 className="font-semibold">Invoices to the company</h4>
      {d.ready && !form && <div className="flex flex-wrap items-center gap-3 rounded-lg bg-primary-soft p-3"><p><span className="font-medium">{rupees(d.ready.amount)}</span> before tax for {d.ready.sessions} sessions, {monthRange(d.ready.first_month, d.ready.last_month)}</p><Button onClick={() => setForm({ address: d.address, gstin: d.gstin })}>Make invoice</Button></div>}
      {form && <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void act(`/owner/programmes/${id}/invoices`, form).then(() => setForm(null)).catch(() => undefined); }}>
        <div className="space-y-1"><Label htmlFor={`ca-${id}`}>Company's address (optional)</Label><Textarea id={`ca-${id}`} rows={2} maxLength={300} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} /></div>
        <div className="space-y-1"><Label htmlFor={`cg-${id}`}>Company's GSTIN (optional)</Label><Input id={`cg-${id}`} maxLength={15} value={form.gstin} onChange={(e) => setForm({ ...form, gstin: e.target.value.toUpperCase() })} /></div>
        <div className="flex gap-2"><Button disabled={busy}>Create invoice</Button><Button type="button" variant="ghost" onClick={() => setForm(null)}>Back</Button></div></form>}
      {d.held > 0 && <p className="text-muted-foreground">{d.held} more {d.held === 1 ? "session is" : "sessions are"} held for a later invoice, until five people have come. That way the amount gives nobody away.</p>}
      {!d.ready && !d.held && !d.items.length && <p className="text-muted-foreground">A month can be billed once it is over.</p>}
      {d.items.length > 0 && <ul className="space-y-2">{d.items.map((b) => <Row key={`${b.id}-${b.status}`} b={b} act={act} />)}</ul>}
      {error != null && <ErrorMsg error={error} />}
    </section>
  );
}
