import { useState } from "react";
import { CareRecordView } from "@/components/CareRecord";
import { ConfirmButton } from "@/components/ConfirmButton";
import { PageHeader } from "@/components/PageHeader";
import { ErrorMsg } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select, Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { CrisisBox, fmt, RequireClient, type Schemas } from "./common";

const PARTS = [["sessions", "crSessions"], ["scores", "crScores"], ["mood", "crMood"], ["exercises", "crExercises"]] as const satisfies readonly (readonly [string, Key])[];
type Part = (typeof PARTS)[number][0];

function Body() {
  const t = useT();
  const shares = useFetch<Schemas["SharesOut"]>("/client/care-record/shares");
  const [parts, setParts] = useState<Part[]>(["sessions", "exercises"]);
  const [words, setWords] = useState("");
  const [label, setLabel] = useState("");
  const [days, setDays] = useState("14");
  const [seen, setSeen] = useState<Schemas["CareRecord"] | null>(null);
  const [made, setMade] = useState<Schemas["ShareMadeOut"] | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function run(fn: () => Promise<void>) { setBusy(true); setError(null); try { await fn(); } catch (e) { setError(e); } finally { setBusy(false); } }
  const change = (fn: () => void) => { fn(); setSeen(null); };
  if (made?.status === "crisis") return <CrisisBox message={made.message ?? ""} />;
  return (
    <div className="space-y-5">
      <PageHeader title={t("crTitle")} subtitle={t("crHint")} />
      {made ? (
        <Card><CardHeader><CardTitle>{t("crReady")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
          <p className="break-all rounded-xl bg-primary-soft p-3">{made.link}</p>
          <p>{t("crPin")}: <span className="font-mono text-lg font-semibold tracking-widest">{made.pin}</span></p>
          <p>{t("crPinHint")}</p>
          <div className="flex flex-wrap gap-2"><Button variant="outline" onClick={() => void navigator.clipboard.writeText(made.link!).then(() => setCopied(true))}>{t(copied ? "crCopied" : "crCopy")}</Button><Button onClick={() => { setMade(null); setSeen(null); setCopied(false); }}>{t("crDone")}</Button></div>
        </CardContent></Card>
      ) : (
        <Card><CardHeader><CardTitle>{t("crChoose")}</CardTitle></CardHeader><CardContent><form className="space-y-4 text-sm" onSubmit={(e) => { e.preventDefault(); void run(async () => {
          if (!seen) setSeen(await api<Schemas["CareRecord"]>("/client/care-record/preview", { method: "POST", json: { parts, words } }));
          else { setMade(await api<Schemas["ShareMadeOut"]>("/client/care-record/shares", { method: "POST", json: { parts, words, label, days: Number(days) } })); shares.reload(); }
        }); }}>
          <fieldset className="grid gap-2 sm:grid-cols-2"><legend className="sr-only">{t("crChoose")}</legend>{PARTS.map(([k, name]) => (
            <label key={k} className="flex items-center gap-3 rounded-xl border p-3"><input type="checkbox" checked={parts.includes(k)} onChange={(e) => change(() => setParts(e.target.checked ? [...parts, k] : parts.filter((p) => p !== k)))} />{t(name)}</label>))}</fieldset>
          <div className="space-y-1"><Label htmlFor="cr-words">{t("crWords")}</Label><Textarea id="cr-words" rows={4} maxLength={3000} value={words} onChange={(e) => change(() => setWords(e.target.value))} /></div>
          <p className="text-muted-foreground">{t("crNever")}</p>
          {seen && <><p className="font-medium">{t("crTheySee")}</p><CareRecordView r={seen} />
            <div className="grid gap-3 sm:grid-cols-2"><div className="space-y-1"><Label htmlFor="cr-label">{t("crWho")}</Label><Input id="cr-label" required maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} /></div>
              <div className="space-y-1"><Label htmlFor="cr-days">{t("crDays")}</Label><Select id="cr-days" value={days} onChange={(e) => setDays(e.target.value)}>{["1", "7", "14", "30"].map((d) => <option key={d} value={d}>{d === "1" ? t("crDayOne") : t("crDayCount").replace("{n}", d)}</option>)}</Select></div></div></>}
          {error != null && <ErrorMsg error={error} />}
          <Button disabled={busy || (!parts.length && !words.trim())}>{t(seen ? "crMake" : "crPreview")}</Button>
        </form></CardContent></Card>)}
      {!!shares.data?.items.length && <section className="space-y-2"><h2 className="text-lg font-semibold">{t("crLinks")}</h2><ul className="space-y-2">{shares.data.items.map((s) => (
        <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4 text-sm"><span><span className="font-medium">{s.label}</span><span className="block text-muted-foreground">
          {s.locked ? t("crLocked") : s.opened ? t("crOpened").replace("{n}", String(s.opened)).replace("{when}", fmt(s.last_opened_at!)) : t("crUnopened")} · {t("crEnds").replace("{when}", fmt(s.expires_at))}</span></span>
          <ConfirmButton label={t("crStop")} question={t("crStopAsk")} yes={t("crStopYes")} no={t("crStopNo")} onConfirm={() => api(`/client/care-record/shares/${s.id}`, { method: "DELETE" }).then(shares.reload)} /></li>))}</ul></section>}
    </div>
  );
}
export default function CareRecord() { return <RequireClient><Body /></RequireClient>; }
