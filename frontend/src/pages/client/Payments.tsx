import { useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { RequireClient, type Schemas } from "./common";

type Inv = Schemas["InvoiceOut"];
const day = (iso: string) => new Date(iso).toLocaleDateString([], { dateStyle: "medium" });

function List() {
  const t = useT();
  const { data, error, loading } = useFetch<Schemas["InvoicesOut"]>("/client/invoices");
  if (loading) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4"><PageHeader title={t("payTitle")} />
      {data.items.length === 0 ? <Empty>{t("payNone")}</Empty> : <ul className="space-y-2">{data.items.map((i) => (
        <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card p-3 text-sm">
          <span><span className="font-medium">{rupees(i.total)}</span> · {i.description}<span className="block text-muted-foreground">{i.number} · {i.therapist} · {day(i.created_at)}</span></span>
          <span className="flex items-center gap-2"><Badge>{t(`pay_${i.status}` as Key)}</Badge><Button variant={i.status === "due" ? "default" : "outline"} asChild><Link to={`/client/invoices/${i.id}`}>{t(i.status === "due" ? "payNow" : "open")}</Link></Button></span>
        </li>))}</ul>}
    </div>
  );
}

function Pay({ inv, onDone }: { inv: Inv; onDone: () => void }) {
  const t = useT();
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function said(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/invoices/${inv.id}/paid`, { method: "POST", json: { reference: ref.trim() } }); onDone(); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <Card className="print:hidden"><CardContent className="space-y-4 pt-4 text-sm">
      {inv.upi_link ? (<>
        <p>{t("payHow")}</p>
        <div className="flex flex-wrap items-center gap-4"><div className="rounded-lg border bg-white p-3"><QRCodeSVG value={inv.upi_link} size={168} title={`UPI ${inv.upi_id}`} /></div>
          <div className="space-y-2"><p>{t("payUpiId")}: <span className="font-medium">{inv.upi_id}</span></p><Button asChild className="sm:hidden"><a href={inv.upi_link}>{t("payOpenApp")}</a></Button></div></div>
      </>) : <p>{t("payAsk")}</p>}
      <form onSubmit={(e) => void said(e)} className="flex flex-wrap items-end gap-2">
        <div className="space-y-1"><Label htmlFor="ref">{t("payRef")}</Label><Input id="ref" required minLength={4} maxLength={40} pattern="[A-Za-z0-9\/\-]+" value={ref} onChange={(e) => setRef(e.target.value)} /></div>
        <Button variant="outline" disabled={busy}>{t("payDone")}</Button>
      </form>
      {error != null && <ErrorMsg error={error} />}
    </CardContent></Card>
  );
}

function One({ id }: { id: string }) {
  const t = useT();
  const { data: i, error, loading, reload } = useFetch<Inv>(`/invoices/${id}`);
  if (loading && !i) return <Loading />;
  if (error != null || !i) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4">
      <p className="text-sm print:hidden"><Link className="underline" to="/client/invoices">{t("payTitle")}</Link></p>
      <article className="space-y-4 rounded-xl border bg-card p-6 text-sm">
        <header className="flex flex-wrap justify-between gap-4"><div><h1 className="text-xl font-semibold">{t(i.status === "paid" ? "payReceipt" : "payInvoice")} {i.number}</h1><p className="text-muted-foreground">{day(i.created_at)}</p></div>
          <div className="text-right"><p className="font-medium">{i.issuer.name}</p><p className="max-w-xs whitespace-pre-wrap text-muted-foreground">{i.issuer.address}</p>{i.issuer.gstin && <p className="text-muted-foreground">GSTIN {i.issuer.gstin}</p>}</div></header>
        <p>{i.client}</p>
        <table className="w-full"><tbody>
          <tr className="border-t"><td className="py-2">{i.description}<span className="block text-muted-foreground">{i.therapist}</span></td><td className="text-right">{rupees(i.subtotal)}</td></tr>
          {i.tax > 0 && <tr className="border-t"><td className="py-2">GST {i.tax_percent}%</td><td className="text-right">{rupees(i.tax)}</td></tr>}
          <tr className="border-t font-semibold"><td className="py-2">{t("payTotal")}</td><td className="text-right">{rupees(i.total)}</td></tr>
        </tbody></table>
        <p role="status">{i.status === "paid" ? `${t("pay_paid")} · ${day(i.paid_at!)}${i.reference ? ` · ${i.reference}` : ""}` : i.status === "reported" ? t("payWaiting") : i.status === "void" ? t("pay_void") : i.due_on ? `${t("dueBy")} ${day(i.due_on)}` : t("pay_due")}</p>
      </article>
      {i.status === "due" && <Pay inv={i} onDone={reload} />}
      {i.status === "paid" && <Button variant="outline" className="print:hidden" onClick={() => window.print()}>{t("payPrint")}</Button>}
    </div>
  );
}
function Body() { const { id } = useParams(); return id ? <One key={id} id={id} /> : <List />; }
export default function Payments() { return <RequireClient><Body /></RequireClient>; }
