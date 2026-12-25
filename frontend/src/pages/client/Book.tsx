import { useState } from "react";
import { Packages } from "@/components/Packages";
import { Waitlist } from "@/components/Waitlist";
import { PageHeader } from "@/components/PageHeader";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useLang, useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { fmt, RequireClient, type Schemas } from "./common";

type Slot = Schemas["SlotOut"];

function Body() {
  const t = useT();
  const lang = useLang();
  const { therapistId } = useParams();
  const slots = useFetch<Schemas["AvailabilityOut"]>(`/therapists/${therapistId}/availability`);
  const [params] = useSearchParams();
  const moving = params.get("move"); // the booking being moved, or null for a new one
  const [picked, setSlot] = useState<Slot | null>(null);
  const slot = picked ?? slots.data?.items.find((s) => String(s.id) === params.get("slot")) ?? null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [booking, setBooking] = useState<{ id: number } | null>(null);

  const days = new Map<string, Slot[]>();
  slots.data?.items.forEach((s) => {
    const day = new Date(s.starts_at).toLocaleDateString(lang === "hi" ? "hi-IN" : [], { weekday: "long", day: "numeric", month: "long" });
    days.set(day, [...(days.get(day) ?? []), s]);
  });

  async function confirm() {
    if (!slot) return;
    setBusy(true); setError(null);
    try { setBooking(await api<{ id: number }>(moving ? `/bookings/${encodeURIComponent(moving)}/reschedule` : "/bookings", { method: "POST", json: { availability_slot_id: slot.id } })); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }

  if (booking) return (
    <div className="space-y-3">
      <PageHeader title={t(moving ? "moveDone" : "bookDone")} />
      <p>{slot && fmt(slot.starts_at)}</p>
      {moving ? <Button asChild><Link to="/client">{t("moveBack")}</Link></Button>
        : <Button asChild><Link to={`/client/intake/${booking.id}`}>{t("bookIntake")}</Link></Button>}
    </div>
  );
  return (
    <div className="space-y-4">
      <PageHeader title={t(moving ? "moveTitle" : "bookTitle")} subtitle={moving ? t("moveHint") : undefined} />
      {slots.loading && <Loading />}
      {slots.error != null && <ErrorMsg error={slots.error} />}
      {slots.data?.items.length === 0 && <Empty>{t("bookNone")}</Empty>}
      {[...days].map(([day, items]) => (
        <section key={day} className="space-y-2" aria-label={day}><h2 className="font-semibold">{day}</h2>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">{items.map((s) => (
            <Card key={s.id} className={slot?.id === s.id ? "border-primary" : ""}><CardContent className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <span className="font-medium">{new Date(s.starts_at).toLocaleTimeString(lang === "hi" ? "hi-IN" : [], { timeStyle: "short" })}</span>
              <Button aria-pressed={slot?.id === s.id} aria-describedby={`d${s.id}`} variant={slot?.id === s.id ? "default" : "outline"} onClick={() => { setSlot(s); setError(null); }}>{t("bookSelect")}</Button>
              <span id={`d${s.id}`} className="sr-only">{fmt(s.starts_at)}</span>
            </CardContent></Card>))}</div>
        </section>
      ))}
      {(slot || error != null) && <div className="sticky bottom-20 z-20 space-y-2 rounded-xl border bg-background p-3 shadow-lg lg:bottom-4">
        {error != null && <ErrorMsg error={error} />}
        {slot && <Button className="w-full sm:w-auto" disabled={busy} onClick={() => void confirm()}>{busy ? t("bookBusy") : `${t("bookConfirm")} ${fmt(slot.starts_at)}`}</Button>}</div>}
      {!moving && therapistId && <><Waitlist therapistId={therapistId} /><Packages therapistId={therapistId} /></>}
    </div>
  );
}

export default function Book() { return <RequireClient><Body /></RequireClient>; }
