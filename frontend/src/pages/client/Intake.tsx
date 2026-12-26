import { useEffect, useState } from "react";
import { PageHeader } from "@/components/PageHeader";
import { Link, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input, Textarea } from "@/components/ui/input";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api, ApiError } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { CrisisBox, RequireClient, type Schemas } from "./common";

type Result = Schemas["IntakeSubmitOut"];
type Field = Schemas["IntakeField"];

/** One question of the form. The therapist's editor shows the same thing as a preview. */
export function Question({ f, value, onChange }: { f: Field; value: string; onChange: (v: string) => void }) {
  const t = useT();
  const picks = f.type === "yes_no" ? [["yes", t("inYes")], ["no", t("inNo")]] : f.type === "choice" ? (f.options ?? []).map((o) => [o, o]) : null;
  const label = <>{f.label}{!f.required && <span className="font-normal text-muted-foreground"> ({t("inOptional")})</span>}</>;
  if (picks) return (
    <fieldset className="space-y-2"><legend className="text-sm font-medium">{label}</legend><div className="flex flex-wrap gap-2">{picks.map(([v, text]) => (
      <label key={v} className="flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm has-[:checked]:border-primary has-[:checked]:bg-primary-soft">
        <input type="radio" name={f.id} required={f.required ?? undefined} checked={value === v} onChange={() => onChange(v)} />{text}</label>))}</div></fieldset>
  );
  const box = { id: f.id, required: f.required ?? undefined, value };
  return (
    <div className="space-y-1"><Label htmlFor={f.id}>{label}</Label>
      {f.type === "text" ? <Input {...box} maxLength={300} onChange={(e) => onChange(e.target.value)} /> : <Textarea {...box} maxLength={2000} onChange={(e) => onChange(e.target.value)} />}</div>
  );
}

function Body() {
  const t = useT();
  const { bookingId } = useParams();
  const form = useFetch<Schemas["IntakeFormOut"]>(`/bookings/${bookingId}/intake-form`);
  const sent = useFetch<Schemas["IntakeResponseOut"]>(`/bookings/${bookingId}/intake-response`);  // 404 until it is sent
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<Result | null>(null);

  // The therapist may change the form while it is open: keep what still belongs to a question.
  useEffect(() => { if (form.data) setAnswers((a) => Object.fromEntries(Object.entries(a).filter(([k, v]) => form.data!.fields.some((f) => f.id === k && (f.type !== "choice" || f.options?.includes(v)))))); }, [form.data]);

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setDone(await api<Result>(`/bookings/${bookingId}/intake-response`, { method: "POST", json: { answers: Object.fromEntries(Object.entries(answers).filter(([, v]) => v)) } })); }
    catch (err) { setError(err); if (err instanceof ApiError && err.status === 422) form.reload(); } finally { setBusy(false); }
  }

  if (done?.safety.flagged) return <CrisisBox message={done.safety.message ?? ""} />;
  if (done) return <div className="space-y-3"><p>{t("inSaved")}</p><Button asChild><Link to="/client">{t("toHome")}</Link></Button></div>;
  if ((form.loading && !form.data) || sent.loading) return <Loading />;
  if (sent.data) return <div className="space-y-3"><PageHeader title={t("inTitle")} /><p>{t("inSent")}</p><Button asChild><Link to="/client">{t("toHome")}</Link></Button></div>;
  if (form.error != null) return <ErrorMsg error={form.error} />;
  if (!form.data?.fields.length) return <Empty>{t("inNone")}</Empty>;
  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-4">
      <PageHeader title={t("inTitle")} />
      {form.data.fields.map((f) => <Question key={f.id} f={f} value={answers[f.id] ?? ""} onChange={(v) => setAnswers({ ...answers, [f.id]: v })} />)}
      {error != null && <ErrorMsg error={error} />}
      <Button disabled={busy}>{busy ? t("wait") : t("send")}</Button>
    </form>
  );
}

export default function Intake() { return <RequireClient><Body /></RequireClient>; }
