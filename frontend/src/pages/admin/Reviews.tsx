import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/PageHeader";
import { Stars } from "@/components/Reviews";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";
import { RequireAdmin } from "./Admin";

function Body() {
  const { data, error, reload } = useFetch<Schemas["ReviewQueueOut"]>("/admin/reviews");
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const decide = (id: number, decision: string) => { setFailed(null); void api(`/admin/reviews/${id}`, { method: "POST", json: { decision } }).then(reload).catch(setFailed); };
  return (
    <div className="space-y-4"><p className="text-sm"><Link className="underline" to="/admin">Verification queue</Link></p><PageHeader title="Reviews to check" />
      <p className="text-sm text-muted-foreground">Decline a review that names someone, gives away who wrote it, promises results or is abusive. A low rating is not a reason.</p>
      {failed != null && <ErrorMsg error={failed} />}
      {data.items.length === 0 ? <Empty>Nothing to check.</Empty> : <ul className="space-y-3">{data.items.map((r) => <li key={r.id} className="space-y-2 rounded-xl border bg-card p-4 text-sm"><p className="font-medium">For {r.therapist}</p><Stars n={r.stars} /><p>{r.text || "No words, only stars."}</p>
        <div className="flex gap-2"><Button onClick={() => decide(r.id, "published")}>Publish</Button><Button variant="outline" onClick={() => decide(r.id, "declined")}>Decline</Button></div></li>)}</ul>}</div>
  );
}
export default function Reviews() { return <RequireAdmin><Body /></RequireAdmin>; }
