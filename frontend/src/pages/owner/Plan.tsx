import { useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { dayText } from "@/lib/utils";
import type { Schemas } from "../client/common";
import type { Practice } from "./common";
import { PlanCards } from "./PlanCards";

const STATUS = { waiting: "being checked", confirmed: "received", declined: "not found" };

function Pay({ p, plan, upi, onDone, onClose }: { p: Practice; plan: Schemas["PlanInfo"]; upi: string; onDone: () => void; onClose: () => void }) {
  const [months, setMonths] = useState<1 | 12>(1);
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const link = useFetch<Schemas["PayLink"]>(`/owner/practices/${p.id}/plan/pay`, { plan: plan.key, months });
  async function said(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/owner/practices/${p.id}/plan`, { method: "POST", json: { plan: plan.key, months, reference: reference.trim() } }); onDone(); } catch (err) { setError(err); setBusy(false); }
  }
  return (
    <Card><CardHeader><CardTitle>Pay for {plan.name}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      <fieldset className="flex flex-wrap gap-4"><legend className="mb-1 font-medium">For how long?</legend>{([[1, `One month, ${rupees(plan.price)}`], [12, `One year, ${rupees(plan.year)}`]] as const).map(([m, t]) => <label key={m} className="flex items-center gap-2"><input type="radio" name={`months-${p.id}`} checked={months === m} onChange={() => setMonths(m)} />{t}</label>)}</fieldset>
      {link.error != null ? <ErrorMsg error={link.error} /> : link.data && <div className="space-y-2"><p>Pay <span className="font-semibold">{rupees(link.data.amount)}</span> with any UPI app to <span className="font-medium">{upi}</span></p><div className="inline-block rounded-lg border bg-white p-3"><QRCodeSVG value={link.data.upi_link} size={160} title="UPI code for your plan" /></div></div>}
      <form className="space-y-2" onSubmit={(e) => void said(e)}><Label htmlFor={`plan-ref-${p.id}`}>After paying, enter the transaction number</Label>
        <div className="flex flex-wrap gap-2"><Input id={`plan-ref-${p.id}`} className="max-w-xs" required minLength={4} maxLength={40} pattern="[A-Za-z0-9\/\-]+" title="Letters, numbers, - and /" autoComplete="off" value={reference} onChange={(e) => setReference(e.target.value)} /><Button disabled={busy}>I have paid</Button><Button type="button" variant="ghost" onClick={onClose}>Back</Button></div></form>
      {error != null && <ErrorMsg error={error} />}
      <p className="text-muted-foreground">We check that the money arrived, then your plan starts. It does not renew by itself. Days you already have are kept.</p>
    </CardContent></Card>
  );
}

export function PlanPage({ p }: { p: Practice }) {
  const { data, error, reload } = useFetch<Schemas["PracticePlanOut"]>(`/owner/practices/${p.id}/plan`);
  const [chosen, setChosen] = useState<string | null>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  if (!data.on) return <Card><CardHeader><CardTitle>{p.name}</CardTitle></CardHeader><CardContent className="text-sm">Everything in Saarthi is included at the moment. There is nothing to pay.</CardContent></Card>;
  const plan = data.plans.find((x) => x.key === chosen);
  const waiting = data.payments.some((x) => x.status === "waiting");
  const over = !data.trial_until && data.plan === "starter";
  return (
    <section className="space-y-4" aria-label={p.name}><h2 className="text-lg font-semibold">{p.name}</h2>
      <p className="rounded-xl bg-primary-soft p-4 text-sm">{data.trial_until ? `You are trying everything until ${dayText(data.trial_until)}.` : over ? "You are on the free Starter plan." : `Paid until ${data.paid_until ? dayText(data.paid_until) : ""}.`} If a plan ends, your sessions, clients and records carry on as before. Only adding therapists, companies or a web address waits.</p>
      {waiting && <p role="status" className="text-sm">We are checking your last payment.</p>}
      {plan ? <Pay p={p} plan={plan} upi={data.upi_id} onClose={() => setChosen(null)} onDone={() => { setChosen(null); reload(); }} />
        : <PlanCards plans={data.plans} current={data.trial_until ? undefined : data.plan} action={(x) => x.price > 0 && !waiting && (x.therapists < data.therapists_now ? <p className="text-muted-foreground">You have {data.therapists_now} therapists.</p> : <Button variant={x.key === data.plan && !data.trial_until ? "outline" : "default"} onClick={() => setChosen(x.key)}>{x.key === data.plan && !data.trial_until ? "Add more time" : `Choose ${x.name}`}</Button>)} />}
      {data.payments.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="text-muted-foreground"><th className="py-2">Date</th><th>Plan</th><th>Amount</th><th>Transaction</th><th>Status</th></tr></thead><tbody>{data.payments.map((x) => <tr key={x.id} className="border-t"><td className="py-2">{dayText(x.created_at)}</td><td>{x.plan}, {x.months === 12 ? "one year" : "one month"}</td><td>{rupees(x.amount)}</td><td>{x.reference}</td><td><Badge>{STATUS[x.status]}</Badge></td></tr>)}</tbody></table></div>}
    </section>
  );
}
