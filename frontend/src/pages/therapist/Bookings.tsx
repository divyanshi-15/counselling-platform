import { NameWithAvatar } from "@/components/Avatar";
import { PageHeader } from "@/components/PageHeader";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useFetch } from "@/lib/useFetch";
import { Shell, fmt, type Schemas } from "./common";

type Item = Schemas["TherapistBookingsOut"]["items"][number];

function Body() {
  const [now] = useState(() => Date.now());
  const [shown, setShown] = useState(10);
  const { data, error, loading } = useFetch<Schemas["TherapistBookingsOut"]>("/therapists/me/bookings");
  if (loading) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  const ahead = (b: Item) => b.status !== "cancelled" && new Date(b.ends_at ?? b.starts_at).getTime() > now;
  const next = data.items.filter(ahead).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const past = data.items.filter((b) => !ahead(b)).sort((a, b) => b.starts_at.localeCompare(a.starts_at));
  const list = (items: Item[]) => (
    <ul className="space-y-2">{items.map((b) => (
            <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3">
              <div>
                <NameWithAvatar name={b.client.name}><span className="font-medium">{b.client.name ?? `Client #${b.client.id}`}</span></NameWithAvatar>
                <p className="text-sm text-muted-foreground">{fmt(b.starts_at)}</p>
              </div>
              <div className="flex items-center gap-2">
                <Badge className="text-muted-foreground">{b.status}</Badge>
                <Button variant="outline" asChild><Link to={`/therapist/bookings/${b.id}`}>Open</Link></Button>
              </div>
            </li>
    ))}</ul>
  );
  return (
    <div className="space-y-4">
      <PageHeader title="Bookings" />
      {data.items.length === 0 && <Empty>No bookings yet.</Empty>}
      {data.items.length > 0 && <section className="space-y-2" aria-labelledby="up"><h2 id="up" className="font-semibold">Coming up</h2>{next.length ? list(next) : <Empty>Nothing booked at the moment.</Empty>}</section>}
      {past.length > 0 && <section className="space-y-2" aria-labelledby="gone"><h2 id="gone" className="font-semibold">Past and cancelled</h2>{list(past.slice(0, shown))}
        {past.length > shown && <Button variant="ghost" onClick={() => setShown(shown + 20)}>Show older</Button>}</section>}
    </div>
  );
}
export default function Bookings() { return <Shell><Body /></Shell>; }
