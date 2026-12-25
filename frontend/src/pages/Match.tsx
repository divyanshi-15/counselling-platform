import { useEffect, useState } from "react";
import { Check, Minus } from "lucide-react";
import { Link } from "react-router-dom";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg } from "@/components/states";
import { TherapistCard } from "@/components/TherapistCard";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { fmt, type Schemas } from "./client/common";

const CONCERNS = ["anxiety", "low_mood", "sleep", "work_study", "relationships", "family", "grief", "change", "self_worth"] as const;
type Concern = (typeof CONCERNS)[number];
const FEES = ["1000", "1500", "2000", "3000"];

const NONE = { language: "", max_fee: "", time: "", format: "" };
/** Kept in memory only, so going back from a profile shows the same list. Reloading or closing the page forgets it. */
let kept: { concerns: Concern[]; f: typeof NONE; items: Schemas["Match"][] | null } = { concerns: [], f: NONE, items: null };

/** A few choices, then therapists with plain reasons. Nothing is typed, and nothing is saved. */
export default function Match() {
  const t = useT();
  const [concerns, setConcerns] = useState<Concern[]>(kept.concerns);
  const [f, setF] = useState(kept.f);
  const [items, setItems] = useState<Schemas["Match"][] | null>(kept.items);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { kept = { concerns, f, items }; }, [concerns, f, items]);
  const pick = (k: keyof typeof f, label: Key, options: [string, string][]) => (
    <div className="space-y-1"><Label htmlFor={`m-${k}`}>{t(label)}</Label><Select id={`m-${k}`} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })}><option value="">{t("maAny")}</option>{options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}</Select></div>);
  async function find(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    const json = { concerns, language: f.language || null, max_fee: f.max_fee ? Number(f.max_fee) : null, time: f.time || null, format: f.format || null };
    try { setItems((await api<Schemas["MatchOut"]>("/match", { method: "POST", json })).items); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  const words = (r: Schemas["Reason"]) => r.kind === "concern" ? t(`ma_${r.concern!}` as Key) : t(`maWhy_${r.kind}` as Key);
  return (
    <div className="space-y-6">
      <PageHeader title={t("maTitle")} subtitle={t("maHint")} />
      <form className="space-y-5 rounded-2xl border bg-card p-5 text-sm shadow-sm" onSubmit={(e) => void find(e)}>
        <fieldset className="space-y-2"><legend className="font-medium">{t("maConcerns")}</legend><div className="flex flex-wrap gap-2">{CONCERNS.map((c) => {
          const on = concerns.includes(c);
          return <label key={c} className={cn("flex min-h-10 cursor-pointer items-center rounded-full border px-4 has-focus-visible:outline-2 has-focus-visible:outline-primary", on ? "border-primary bg-primary text-primary-foreground" : "hover:border-primary", !on && concerns.length === 3 && "cursor-not-allowed opacity-50")}>
            <input type="checkbox" className="sr-only" checked={on} disabled={!on && concerns.length === 3} onChange={() => setConcerns(on ? concerns.filter((x) => x !== c) : [...concerns, c])} />{t(`ma_${c}` as Key)}</label>;
        })}</div></fieldset>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {pick("language", "maLanguage", [["en", "English"], ["hi", "हिन्दी"]])}
          {pick("max_fee", "maFee", FEES.map((v) => [v, `₹${Number(v).toLocaleString("en-IN")}`]))}
          {pick("time", "maTime", (["morning", "afternoon", "evening", "weekend"] as const).map((v) => [v, t(`ma_${v}` as Key)]))}
          {pick("format", "maFormat", [["online", t("ma_online")], ["in_person", t("ma_in_person")]])}</div>
        <div className="flex flex-wrap items-center gap-3"><Button disabled={busy}>{t("maFind")}</Button><span className="text-muted-foreground">{t("maPrivate")}</span></div>
        {error != null && <ErrorMsg error={error} />}
      </form>
      <div aria-live="polite">{items && (items.length === 0 ? <Empty>{t("maNone")} <Link className="underline" to="/directory">{t("maAll")}</Link></Empty> : <section className="space-y-4">
        <h2 className="text-lg font-semibold">{t("maResults")}</h2><p className="text-sm text-muted-foreground">{t("maOrder")}</p>
        <ul className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">{items.map((m) => (
          <li key={m.therapist.id} className="flex flex-col gap-2">
            {(m.reasons.length > 0 || m.next_free) && <ul className="space-y-1 rounded-2xl bg-primary-soft p-3 text-sm">{m.reasons.map((r, i) => (
              <li key={i} className={cn("flex items-center gap-2", !r.met && "text-muted-foreground")}>{r.met ? <Check className="h-4 w-4 shrink-0 text-primary" aria-hidden /> : <Minus className="h-4 w-4 shrink-0" aria-hidden />}{words(r)}{!r.met && ` (${t("maNot")})`}</li>))}
              {m.next_free && <li className="pt-1 font-medium">{t("maNext")}: {fmt(m.next_free)}</li>}</ul>}
            <div className="flex-1"><TherapistCard t={m.therapist} showPractice /></div></li>))}</ul></section>)}</div>
      <p className="text-sm text-muted-foreground">{t("ctCrisis")}</p>
    </div>
  );
}
