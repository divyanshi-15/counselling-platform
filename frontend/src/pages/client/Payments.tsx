import { useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { Link, useParams, useSearchParams } from "react-router-dom";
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
import { dayText } from "@/lib/utils";
import { useFetch } from "@/lib/useFetch";
import { RequireClient, type Schemas } from "./common";

type Inv = Schemas["InvoiceOut"];
const day = (iso: string) => dayText(iso, document.documentElement.lang);

function List() {
  const t = useT();
  const { data, error, loading } = useFetch<Schemas["InvoicesOut"]>("/client/invoices");
  if (loading) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4"><PageHeader title={t("payTitle")} />
      <MyProgrammes /><MyPackages />
      {data.items.length === 0 ? <Empty>{t("payNone")}</Empty> : <ul className="space-y-2">{data.items.map((i) => (
        <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card p-3 text-sm">
          <span><span className="font-medium">{rupees(i.total)}</span> · {i.description}<span className="block text-muted-foreground">{i.number} · {i.therapist} · {day(i.created_at)}</span></span>
          <span className="flex items-center gap-2"><Badge>{t(`pay_${i.status}` as Key)}</Badge><Button variant={i.status === "due" ? "default" : "outline"} asChild><Link to={`/client/invoices/${i.id}`}>{t(i.status === "due" ? "payNow" : "open")}</Link></Button></span>
        </li>))}</ul>}
    </div>
  );
}

function MyProgrammes() {
  const t = useT();
  const { data } = useFetch<Schemas["MyProgrammesOut"]>("/client/programmes");
  return (
    <section className="space-y-2 text-sm">{data?.items.map((p, n) => <p key={n} className="rounded-lg border bg-card p-3 font-medium">{p.open
      ? t("coLeft").replace("{company}", p.company).replace("{left}", String(p.left)).replace("{n}", String(p.sessions_each)).replace("{practice}", p.practice).replace("{day}", day(`${p.ends_on}T00:00:00`))
      : t("coEnded").replace("{company}", p.company)}</p>)}
      <p><Link className="underline" to="/join">{t("coHave")}</Link></p></section>
  );
}

function MyPackages() {
  const t = useT();
  const { data } = useFetch<Schemas["ClientPackagesOut"]>("/client/packages");
  if (!data?.items.length) return null;
  return (
    <section className="space-y-2"><h2 className="text-lg font-semibold">{t("pkMine")}</h2><ul className="space-y-2">{data.items.map((p) => (
      <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card p-3 text-sm">
        <span><span className="font-medium">{p.title}</span> · {t("pkLeft").replace("{n}", String(p.left)).replace("{of}", String(p.sessions))}<span className="block text-muted-foreground">{p.therapist} · {t("pkUseBy")} {day(p.expires_on)}</span></span>
        <span className="flex items-center gap-2"><Badge>{t(`pk_${p.status}` as Key)}</Badge>
          {p.status === "to_pay" && <Button asChild><Link to={`/client/invoices/${p.invoice_id}`}>{t("payNow")}</Link></Button>}
          {p.status === "ready" && <Button variant="outline" asChild><Link to={`/client/book/${p.therapist_id}`}>{t("pkBook")}</Link></Button>}</span>
      </li>))}</ul></section>
  );
}

function PayOnline({ inv }: { inv: Inv }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function go() {
    setBusy(true); setError(null);
    try { window.location.assign((await api<Schemas["CheckoutOut"]>(`/invoices/${inv.id}/checkout`, { method: "POST" })).url); } catch (e) { setError(e); setBusy(false); }
  }
  return (
    <Card className="print:hidden"><CardContent className="space-y-3 pt-4 text-sm"><p>{t("payOnlineHint")}</p>
      <Button disabled={busy} onClick={() => void go()}>{t("payOnline").replace("{amount}", rupees(inv.total))}</Button>{error != null && <ErrorMsg error={error} />}</CardContent></Card>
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
  const [params, setParams] = useSearchParams();
  const returned = params.has("returned"); // back from the payment page: ask the server to check, whatever the address says
  const [unsure, setUnsure] = useState(false);
  useEffect(() => {
    if (!returned) return;
    let live = true;
    void api<Inv>(`/invoices/${id}/checkout/check`, { method: "POST" }).then((r) => { if (live) setUnsure(r.status === "due"); }).catch(() => { if (live) setUnsure(true); })
      .finally(() => { if (live) { setParams({}, { replace: true }); reload(); } });
    return () => { live = false; };
  }, [returned, id, setParams, reload]);
  if (loading && !i) return <Loading />;
  if (error != null || !i) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4">
      <p className="text-sm print:hidden"><Link className="underline" to="/client/invoices">{t("payTitle")}</Link></p>
      <article className="space-y-4 rounded-xl border bg-card p-6 text-sm">
        <header className="flex flex-wrap justify-between gap-4"><div><h1 className="text-xl font-semibold">{t(i.status === "paid" || i.status === "refunded" ? "payReceipt" : "payInvoice")} {i.number}</h1><p className="text-muted-foreground">{day(i.created_at)}</p></div>
          <div className="text-right"><p className="font-medium">{i.issuer.name}</p><p className="max-w-xs whitespace-pre-wrap text-muted-foreground">{i.issuer.address}</p>{i.issuer.gstin && <p className="text-muted-foreground">GSTIN {i.issuer.gstin}</p>}</div></header>
        <p>{i.client}</p>
        <table className="w-full"><tbody>
          <tr className="border-t"><td className="py-2">{i.description}<span className="block text-muted-foreground">{i.therapist}</span></td><td className="text-right">{rupees(i.subtotal)}</td></tr>
          {i.tax > 0 && <tr className="border-t"><td className="py-2">GST {i.tax_percent}%</td><td className="text-right">{rupees(i.tax)}</td></tr>}
          <tr className="border-t font-semibold"><td className="py-2">{t("payTotal")}</td><td className="text-right">{rupees(i.total)}</td></tr>
          {i.refunded > 0 && <tr className="border-t"><td className="py-2">{t("pay_refunded")}</td><td className="text-right">{rupees(i.refunded)}</td></tr>}
        </tbody></table>
        <p role="status">{i.status === "paid" ? `${t("pay_paid")} · ${day(i.paid_at!)}${i.reference ? ` · ${i.reference}` : ""}` : i.status === "reported" ? t("payWaiting") : i.status === "void" || i.status === "refunded" ? t(`pay_${i.status}`) : i.due_on ? `${t("dueBy")} ${day(i.due_on)}` : t("pay_due")}</p>
      </article>
      {unsure && i.status === "due" && <p role="status" className="rounded-md bg-primary-soft p-3 text-sm">{t("payUnsure")}</p>}
      {i.online && <PayOnline inv={i} />}
      {i.status === "due" && <Pay inv={i} onDone={reload} />}
      {(i.status === "paid" || i.status === "refunded") && <Button variant="outline" className="print:hidden" onClick={() => window.print()}>{t("payPrint")}</Button>}
    </div>
  );
}
function Body() { const { id } = useParams(); return id ? <One key={id} id={id} /> : <List />; }
export default function Payments() { return <RequireClient><Body /></RequireClient>; }
