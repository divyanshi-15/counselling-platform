import { useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { fragmentToken } from "@/lib/invite";
import { rupees } from "@/lib/money";
import { dayText, monthRange } from "@/lib/utils";
import type { Schemas } from "./client/common";

type Invoice = Schemas["CompanyInvoiceOut"];
const STATUS = { due: "to pay", reported: "payment being checked", paid: "paid", void: "cancelled" };

function Pay({ inv, token, onDone }: { inv: Invoice; token: string; onDone: (i: Invoice) => void }) {
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function said(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { onDone(await api<Invoice>("/company-invoice/paid", { method: "POST", json: { token, reference: reference.trim() } })); } catch (err) { setError(err); setBusy(false); }
  }
  return (
    <Card className="print:hidden"><CardHeader><CardTitle>How to pay</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {!inv.upi_link && !inv.bank_details && <p>{inv.issuer.name} has not added its payment details yet. Please ask them how to pay.</p>}
      {inv.bank_details && <div><p className="font-medium">Bank transfer</p><p className="whitespace-pre-line">{inv.bank_details}</p><p>Please write {inv.number} in the remarks.</p></div>}
      {inv.upi_link && <div className="space-y-2"><p className="font-medium">UPI: {inv.upi_id}</p><div className="inline-block rounded-lg border bg-white p-3"><QRCodeSVG value={inv.upi_link} size={160} title={`UPI code for ${inv.number}`} /></div></div>}
      <form className="space-y-2 border-t pt-4" onSubmit={(e) => void said(e)}><Label htmlFor="ref">After paying, enter the transaction or UTR number</Label>
        <div className="flex flex-wrap gap-2"><Input id="ref" className="max-w-xs" required minLength={4} maxLength={40} pattern="[A-Za-z0-9\/\-]+" title="Letters, numbers, - and /" autoComplete="off" value={reference} onChange={(e) => setReference(e.target.value)} /><Button disabled={busy}>We have paid</Button></div></form>
      {error != null && <ErrorMsg error={error} />}
    </CardContent></Card>
  );
}

/** For the company's accounts team, opened from a private link. */
export function CompanyInvoice() {
  const [token] = useState(() => fragmentToken("company-invoice"));
  const [inv, setInv] = useState<Invoice | null>(null);
  const [error, setError] = useState<unknown>(token ? null : new Error("This page needs the link the practice sent you."));
  useEffect(() => { if (token) api<Invoice>("/company-invoice", { method: "POST", json: { token } }).then(setInv).catch(setError); }, [token]);
  if (error != null) return <ErrorMsg error={error} />;
  if (!inv || !token) return <Loading />;
  const party = (title: string, name: string, address?: string, gstin?: string) => <div><p className="text-muted-foreground">{title}</p><p className="font-semibold">{name}</p>{address && <p className="whitespace-pre-line">{address}</p>}{gstin && <p>GSTIN {gstin}</p>}</div>;
  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <Card><CardContent className="space-y-5 pt-6 text-sm">
        <div className="flex flex-wrap items-center gap-3"><h1 className="text-2xl font-semibold">Invoice {inv.number}</h1><Badge>{STATUS[inv.status]}</Badge><Button className="ml-auto print:hidden" variant="outline" onClick={() => window.print()}>Print or save as PDF</Button></div>
        <div className="grid gap-4 sm:grid-cols-2">{party("From", inv.issuer.name, inv.issuer.address, inv.issuer.gstin)}{party("To", inv.bill_to.company, inv.bill_to.address, inv.bill_to.gstin)}</div>
        <p>Dated {dayText(inv.created_at)}. {inv.status === "due" && `Please pay by ${dayText(inv.due_on)}.`}{inv.status === "paid" && inv.paid_at && `Paid on ${dayText(inv.paid_at)}${inv.reference ? `, reference ${inv.reference}` : ""}.`}</p>
        <table className="w-full text-left"><thead><tr className="text-muted-foreground"><th className="py-2">For</th><th>Sessions</th><th className="text-right">Each</th><th className="text-right">Amount</th></tr></thead>
          <tbody><tr className="border-t"><td className="py-2">Counselling sessions for staff, {monthRange(inv.first_month, inv.last_month)}</td><td>{inv.sessions}</td><td className="text-right">{rupees(inv.price)}</td><td className="text-right">{rupees(inv.subtotal)}</td></tr></tbody>
          <tfoot>{inv.tax > 0 && <tr className="border-t"><td className="py-2" colSpan={3}>GST {inv.tax_percent}%</td><td className="text-right">{rupees(inv.tax)}</td></tr>}<tr className="border-t text-base font-semibold"><td className="py-2" colSpan={3}>Total</td><td className="text-right">{rupees(inv.total)}</td></tr></tfoot></table>
        <p className="text-muted-foreground">Staff use this programme in private, so the invoice gives no names, dates or departments.</p>
      </CardContent></Card>
      {inv.status === "due" && <Pay inv={inv} token={token} onDone={setInv} />}
      {inv.status === "reported" && <p role="status" className="rounded-xl bg-primary-soft p-4 text-sm">Thank you. {inv.issuer.name} will check that the payment ({inv.reference}) arrived.</p>}
    </div>
  );
}
