import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Video } from "lucide-react";
import { Avatar } from "@/components/Avatar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { ClientChecks } from "@/components/SessionCheck";
import { ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { Shell, fmt, type Schemas } from "./common";
import { NoteDraft } from "./NoteDraft";
import { Intake, Notes } from "./SessionParts";

function Body() {
  const { bookingId = "" } = useParams();
  const bookings = useFetch<Schemas["TherapistBookingsOut"]>("/therapists/me/bookings");
  const [version, setVersion] = useState(0);
  const [openedAt] = useState(() => Date.now());
  const b = bookings.data?.items.find((x) => String(x.id) === bookingId);
  if (bookings.loading) return <Loading />;
  if (bookings.error != null) return <ErrorMsg error={bookings.error} />;
  if (!b) return <p>Booking not found.</p>;
  if (b.status === "cancelled") return (
    <div className="space-y-2">
      <h1 className="flex items-center gap-3 text-2xl font-semibold"><Avatar name={b.client.name} size={40} />{b.client.name ?? `Client #${b.client.id}`}</h1>
      <p className="text-muted-foreground">{fmt(b.starts_at)} · This session was cancelled.</p>
      <Button variant="outline" asChild><Link to="/therapist/bookings">Back to bookings</Link></Button>
    </div>
  );
  const started = new Date(b.starts_at).getTime() <= openedAt;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h1 className="flex items-center gap-3 text-2xl font-semibold"><Avatar name={b.client.name} size={40} />{b.client.name ?? `Client #${b.client.id}`}</h1>
          <p className="text-muted-foreground">{fmt(b.starts_at)} · {b.status}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button asChild><Link to={`/therapist/session/${bookingId}`}><Video className="mr-2 h-4 w-4" />Open session room</Link></Button>
          <Button variant="outline" asChild><Link to={`/therapist/clients/${b.client.id}`}>Client file</Link></Button>
          {!started && <ConfirmButton label="Cancel session" question="Cancel this session? The client will be told, and the time comes off your availability." yes="Yes, cancel it" no="Keep it"
            onConfirm={() => api(`/bookings/${bookingId}/cancel`, { method: "POST" }).then(bookings.reload)} />}
        </div>
      </div>
      <Card><CardHeader><CardTitle>From the client</CardTitle></CardHeader><CardContent><ClientChecks clientId={b.client.id} bookingId={b.id} /></CardContent></Card>
      <Card><CardHeader><CardTitle>Intake</CardTitle></CardHeader><CardContent><Intake bookingId={bookingId} /></CardContent></Card>
      <NoteDraft bookingId={bookingId} onSaved={() => setVersion((v) => v + 1)} />
      <Card><CardHeader><CardTitle>Notes</CardTitle></CardHeader><CardContent><Notes key={version} bookingId={bookingId} /></CardContent></Card>
    </div>
  );
}
export default function BookingDetail() { return <Shell><Body /></Shell>; }
