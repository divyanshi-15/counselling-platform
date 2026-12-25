import { useState } from "react";
import { ErrorMsg } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { cn } from "@/lib/utils";
import { CrisisBox, fmt, type Schemas } from "@/pages/client/common";

const ASKED = ["heard", "topic", "fit", "overall"] as const;
type Check = Schemas["CheckOut"];
type Saved = Schemas["CheckSavedOut"];

function useSave(path: string, onSaved: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [crisis, setCrisis] = useState("");
  const [saved, setSaved] = useState(false);
  async function save(json: object) {
    setBusy(true); setError(null); setSaved(false);
    try { const r = await api<Saved>(path, { method: "PUT", json }); if (r.status === "crisis") setCrisis(r.message ?? ""); else { setSaved(true); onSaved(); } }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  return { busy, error, crisis, saved, setSaved, save };
}

function Agenda({ id, start, reload }: { id: number; start: string; reload: () => void }) {
  const t = useT();
  const [text, setText] = useState(start);
  const s = useSave(`/client/bookings/${id}/agenda`, reload);
  if (s.crisis) return <CrisisBox message={s.crisis} />;
  return (
    <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void s.save({ text }); }}>
      <Label htmlFor={`agenda-${id}`}>{t("skAgenda")}</Label>
      <Textarea id={`agenda-${id}`} rows={2} className="min-h-16" maxLength={1000} value={text} onChange={(e) => { setText(e.target.value); s.setSaved(false); }} />
      <p className="text-muted-foreground">{t("skAgendaHint")}</p>
      {s.error != null && <ErrorMsg error={s.error} />}
      {s.saved ? <p role="status">{t("skSaved")}</p> : text.trim() !== start && <Button variant="outline" disabled={s.busy}>{t("skSave")}</Button>}
    </form>
  );
}

function Feedback({ id, start, reload }: { id: number; start: Check; reload: () => void }) {
  const t = useT();
  const [ratings, setRatings] = useState<number[]>(start.ratings ?? [0, 0, 0, 0]);
  const [comment, setComment] = useState(start.comment);
  const [open, setOpen] = useState(false);
  const s = useSave(`/client/bookings/${id}/feedback`, () => { setOpen(false); reload(); });
  if (s.crisis) return <CrisisBox message={s.crisis} />;
  if (!open) return <div className="flex flex-wrap items-center gap-3">{s.saved && <p role="status">{t("skThanks")}</p>}<Button variant="outline" onClick={() => setOpen(true)}>{t(start.ratings ? "skChange" : "skRate")}</Button></div>;
  return (
    <form className="space-y-4 rounded-xl border p-4" onSubmit={(e) => { e.preventDefault(); void s.save({ ratings, comment }); }}>
      <p className="text-muted-foreground">{t("skRateHint")}</p>
      {ASKED.map((q, i) => (
        <fieldset key={q} className="space-y-2"><legend className="font-medium">{t(`sk_${q}` as Key)}</legend>
          <div className="flex items-center gap-1">{[1, 2, 3, 4, 5].map((n) => (
            <label key={n} className={cn("flex h-10 w-10 cursor-pointer items-center justify-center rounded-full border has-focus-visible:outline-2 has-focus-visible:outline-primary", ratings[i] === n ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:border-primary")}>
              <input type="radio" className="sr-only" name={`${q}-${id}`} required checked={ratings[i] === n} onChange={() => setRatings(ratings.map((r, j) => (j === i ? n : r)))} />{n}</label>))}</div>
          <div className="flex w-54 justify-between text-xs text-muted-foreground"><span>{t("skNo")}</span><span>{t("skYes")}</span></div></fieldset>))}
      <div className="space-y-1"><Label htmlFor={`fb-${id}`}>{t("skComment")}</Label><Textarea id={`fb-${id}`} rows={2} className="min-h-16" maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} /></div>
      {s.error != null && <ErrorMsg error={s.error} />}
      <div className="flex gap-2"><Button disabled={s.busy || ratings.includes(0)}>{t("skSend")}</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>{t("skLater")}</Button></div>
    </form>
  );
}

/** Before a session: what the client wants from it. Afterwards: how it was. */
export function MyCheck({ bookingId }: { bookingId: number }) {
  const { data, reload } = useFetch<Check>(`/client/bookings/${bookingId}/check`);
  if (!data) return null;
  return <div className="text-sm">{data.can_write ? <Agenda id={bookingId} start={data.agenda} reload={reload} /> : data.can_rate ? <Feedback key={bookingId} id={bookingId} start={data} reload={reload} /> : null}</div>;
}

const FLAG = { low: "Something was not right for them. Worth asking about at the start of the next session.", drop: "Lower than this client usually rates. Worth asking what was different." };
const SHORT = ["Felt heard", "Right topics", "Right approach", "Helped overall"];

/** For the therapist: one session, or the whole run of them. */
export function ClientChecks({ clientId, bookingId }: { clientId: string | number; bookingId?: number }) {
  const { data, error } = useFetch<Schemas["TherapistChecksOut"]>(`/clients/${clientId}/session-checks`);
  if (error != null) return <ErrorMsg error={error} />;
  const items = data?.items.filter((i) => bookingId === undefined || i.booking_id === bookingId) ?? [];
  if (!data) return null;
  if (!items.length) return <p className="text-sm text-muted-foreground">{bookingId === undefined ? "Nothing yet. Clients can say what they want from a session beforehand, and how it was afterwards." : "The client has not written anything for this session."}</p>;
  return (
    <ul className="space-y-3 text-sm">{items.map((i) => (
      <li key={i.booking_id} className="space-y-2 rounded-xl border p-3">
        {bookingId === undefined && <p className="text-muted-foreground">{fmt(i.starts_at)}</p>}
        {i.agenda && <p><span className="font-medium">Wants to talk about: </span>{i.agenda}</p>}
        {i.ratings && <div className="flex flex-wrap items-center gap-2"><span className="font-medium">Rated {i.average} of 5</span>{i.ratings.map((r, n) => <Badge key={n} className={r <= 2 ? "border-amber-400 bg-amber-50 text-amber-900" : "text-muted-foreground"}>{SHORT[n]} {r}</Badge>)}</div>}
        {i.comment && <p className="whitespace-pre-wrap">{i.comment}</p>}
        {i.flag && <p className="rounded-md border border-amber-400 bg-amber-50 p-2 font-medium text-amber-900">{FLAG[i.flag]}</p>}
      </li>))}</ul>
  );
}
