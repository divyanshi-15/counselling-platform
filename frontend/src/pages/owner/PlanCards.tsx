import type { ReactNode } from "react";
import { rupees } from "@/lib/money";
import type { Schemas } from "../client/common";

export function PlanCards({ plans, current, action }: { plans: Schemas["PlanInfo"][]; current?: string; action?: (p: Schemas["PlanInfo"]) => ReactNode }) {
  return (
    <ul className="grid gap-3 md:grid-cols-3">{plans.map((p) => (
      <li key={p.key} className={`flex flex-col gap-3 rounded-2xl border bg-card p-5 text-sm ${current === p.key ? "border-primary" : ""}`}><div className="flex items-center justify-between"><h3 className="text-lg font-semibold">{p.name}</h3>{current === p.key && <span className="rounded-full bg-primary-soft px-2 py-0.5 text-xs font-medium">Your plan</span>}</div>
        <p><span className="text-2xl font-semibold">{p.price ? rupees(p.price) : "Free"}</span>{p.price > 0 && <span className="text-muted-foreground"> a month, or {rupees(p.year)} a year</span>}</p>
        <ul className="list-disc space-y-1 pl-5"><li>{p.therapists === 1 ? "One therapist" : `Up to ${p.therapists} therapists`}</li><li>Bookings, video, notes, messages and payments</li><li>Crisis checks and alerts</li>{p.extras && <><li>Counselling for companies</li><li>Your own web address</li></>}</ul>
        {action && <div className="mt-auto">{action(p)}</div>}</li>))}</ul>
  );
}
