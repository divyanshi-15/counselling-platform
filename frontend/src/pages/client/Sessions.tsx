import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CancelSession } from "@/components/CancelSession";
import { MyReview } from "@/components/Reviews";
import { PageHeader } from "@/components/PageHeader";
import { MyCheck } from "@/components/SessionCheck";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { fmt, RequireClient, type Schemas } from "./common";

function Row({ b, reload }: { b: Schemas["ClientBooking"]; reload: () => void }) {
  const t = useT();
  const live = b.status !== "cancelled" && !b.past;
  return (
    <li className="space-y-2 rounded-lg border bg-card p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2"><span><span className="font-medium">{fmt(b.starts_at)}</span><span className="block text-muted-foreground">{b.therapist}</span></span>
        {b.status === "cancelled" && <Badge>{t("sesCancelled")}</Badge>}</div>
      {live && <div className="flex flex-wrap gap-2">
        <Button asChild><Link to={`/client/session/${b.id}`}>{t("dashJoin")}</Link></Button>
        <Button variant="outline" asChild><Link to={`/client/intake/${b.id}`}>{t("dashIntake")}</Link></Button>
        <Button variant="outline" asChild><a href={`/api/bookings/${b.id}/calendar`} download>{t("sesCalendar")}</a></Button>
        {b.can_change && <Button variant="outline" asChild><Link to={`/client/book/${b.therapist_id}?move=${b.id}`}>{t("moveSession")}</Link></Button>}
        <CancelSession b={b} onDone={reload} />
      </div>}
      {live && !b.can_change && <p className="text-muted-foreground">{t(b.late_fee == null ? "changeLate" : "changeLateFee")}</p>}
      {b.status !== "cancelled" && <MyCheck bookingId={b.id} />}
    </li>
  );
}
function Body() {
  const t = useT();
  const { data, error, loading, reload } = useFetch<Schemas["ClientBookingsOut"]>("/client/bookings");
  if (loading && !data) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  const next = data.items.filter((b) => !b.past && b.status !== "cancelled").reverse();
  const rest = data.items.filter((b) => b.past || b.status === "cancelled");
  return (
    <div className="space-y-6"><PageHeader title={t("sesTitle")} />
      <section className="space-y-3"><h2 className="text-lg font-semibold">{t("sesNext")}</h2>{next.length ? <ul className="space-y-2">{next.map((b) => <Row key={b.id} b={b} reload={reload} />)}</ul> : <Empty>{t("dashNoUpcoming")}</Empty>}</section>
      {[...new Map(rest.filter((b) => b.past && b.status !== "cancelled").map((b) => [b.therapist_id, b.therapist]))].map(([id, name]) => <MyReview key={id} therapistId={id} name={name} />)}
      {rest.length > 0 && <section className="space-y-3"><h2 className="text-lg font-semibold">{t("sesPast")}</h2><ul className="space-y-2">{rest.map((b) => <Row key={b.id} b={b} reload={reload} />)}</ul></section>}
    </div>
  );
}
export default function Sessions() { return <RequireClient><Body /></RequireClient>; }
