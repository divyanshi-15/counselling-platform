import { useState } from "react";
import { ConfirmButton } from "@/components/ConfirmButton";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { dayText } from "@/lib/utils";
import type { Schemas } from "../client/common";
import { RequireAdmin } from "./Admin";

const STATUS = { waiting: "to check", confirmed: "received", declined: "not found" };

function Body() {
  const { data, error, reload } = useFetch<Schemas["AdminPlanPayments"]>("/admin/plan-payments");
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const decide = (id: number, arrived: boolean) => { setFailed(null); return api(`/admin/plan-payments/${id}`, { method: "POST", json: { arrived } }).then(reload).catch(setFailed); };
  return (
    <div className="space-y-4"><PageHeader title="Plan payments" subtitle="Look for each transaction in Saarthi's bank or UPI account before you confirm it." />
      {failed != null && <ErrorMsg error={failed} />}
      {data.items.length === 0 ? <Empty>No practice has paid for a plan yet.</Empty> : <ul className="space-y-3">{data.items.map((x) => (
        <li key={x.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-card p-4 text-sm"><span className="font-medium">{x.practice}</span><span>{x.plan}, {x.months === 12 ? "one year" : "one month"}</span><span className="font-semibold">{rupees(x.amount)}</span><span className="text-muted-foreground">{x.reference} · {dayText(x.created_at)}{x.covers_until ? ` · until ${dayText(x.covers_until)}` : ""}</span><Badge className="ml-auto">{STATUS[x.status]}</Badge>
          {x.status === "waiting" && <div className="flex w-full flex-wrap gap-2"><ConfirmButton label="Money arrived" question={`Did ${rupees(x.amount)} with transaction ${x.reference} arrive? ${x.practice}'s plan starts now.`} yes="Yes, it arrived" no="Not yet" onConfirm={() => decide(x.id, true)} /><ConfirmButton label="Not found" question={`Tell ${x.practice} that this payment was not found?`} yes="Yes, tell them" no="Keep checking" onConfirm={() => decide(x.id, false)} /></div>}</li>))}</ul>}
    </div>
  );
}
export default function Plans() { return <RequireAdmin><Body /></RequireAdmin>; }
