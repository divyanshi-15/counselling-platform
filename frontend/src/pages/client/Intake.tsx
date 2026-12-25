import { useState } from "react";
import { PageHeader } from "@/components/PageHeader";
import { Link, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/input";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { CrisisBox, RequireClient, type Schemas } from "./common";

type Result = Schemas["IntakeSubmitOut"];

function Body() {
  const t = useT();
  const { bookingId } = useParams();
  const form = useFetch<Schemas["IntakeFormOut"]>(`/bookings/${bookingId}/intake-form`);
  const sent = useFetch<Schemas["IntakeResponseOut"]>(`/bookings/${bookingId}/intake-response`);  // 404 until it is sent
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<Result | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setDone(await api<Result>(`/bookings/${bookingId}/intake-response`, { method: "POST", json: { answers } })); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }

  if (done?.safety.flagged) return <CrisisBox message={done.safety.message ?? ""} />;
  if (done) return <div className="space-y-3"><p>{t("inSaved")}</p><Button asChild><Link to="/client">{t("toHome")}</Link></Button></div>;
  if (form.loading || sent.loading) return <Loading />;
  if (sent.data) return <div className="space-y-3"><PageHeader title={t("inTitle")} /><p>{t("inSent")}</p><Button asChild><Link to="/client">{t("toHome")}</Link></Button></div>;
  if (form.error != null) return <ErrorMsg error={form.error} />;
  if (!form.data?.fields.length) return <Empty>{t("inNone")}</Empty>;
  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-4">
      <PageHeader title={t("inTitle")} />
      {form.data.fields.map((f) => (
        <div key={f.id} className="space-y-1">
          <Label htmlFor={f.id}>{f.label}</Label>
          <Textarea id={f.id} required={f.required ?? undefined} maxLength={2000} value={answers[f.id] ?? ""} onChange={(e) => setAnswers({ ...answers, [f.id]: e.target.value })} />
        </div>
      ))}
      {error != null && <ErrorMsg error={error} />}
      <Button disabled={busy}>{busy ? t("wait") : t("send")}</Button>
    </form>
  );
}

export default function Intake() { return <RequireClient><Body /></RequireClient>; }
