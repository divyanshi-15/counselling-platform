import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { newKey, rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "@/pages/client/common";

/** Packages a therapist offers. Buying makes an invoice; the sessions can be used once it is paid. */
export function Packages({ therapistId }: { therapistId: string }) {
  const t = useT();
  const { user } = useAuth();
  const nav = useNavigate();
  const { data } = useFetch<Schemas["PackagesOut"]>(`/therapists/${therapistId}/packages`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const keys = useRef<Record<number, string>>({});
  if (!data?.items.length) return null;
  async function buy(id: number) {
    if (user?.role !== "client") { nav("/signup"); return; }
    setBusy(true); setError(null); keys.current[id] ??= newKey();
    try { nav(`/client/invoices/${(await api<Schemas["BoughtOut"]>(`/packages/${id}/buy`, { method: "POST", json: { key: keys.current[id] } })).invoice_id}`); }
    catch (e) { setError(e); setBusy(false); }
  }
  return (
    <section className="space-y-2"><h2 className="text-lg font-semibold">{t("pkTitle")}</h2><p className="text-sm text-muted-foreground">{t("pkHint")}</p>
      <ul className="grid gap-2 sm:grid-cols-2">{data.items.map((p) => (
        <li key={p.id} className="flex items-center justify-between gap-3 rounded-lg border bg-card p-4 text-sm">
          <span><span className="font-medium">{p.title}</span><span className="block">{t("pkCount").replace("{n}", String(p.sessions))} · {rupees(p.price)}</span><span className="block text-muted-foreground">{t("pkDays").replace("{n}", String(p.valid_days))}</span></span>
          <Button variant="outline" disabled={busy} onClick={() => void buy(p.id)}>{t("pkBuy")}</Button></li>))}</ul>
      {error != null && <ErrorMsg error={error} />}</section>
  );
}
