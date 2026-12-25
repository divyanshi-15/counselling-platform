import { Check, Circle, Clock } from "lucide-react";
import { Link } from "react-router-dom";
import { ErrorMsg } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";

const TEXT: Record<string, [title: string, todo: string, waiting?: string]> = {
  profile: ["Describe your practice", "Add your details, one document and your page text. AI can draft the page for you."],
  verified: ["Get verified", "Send your practice for checking.", "Our team is checking your documents."],
  published: ["Publish your page", "Put your page where clients can find it."],
  team: ["Add your therapists", "Invite each therapist by email.", "Waiting for a therapist to join and be verified."],
  hours: ["Open times to book", "Each therapist adds their weekly hours under Availability."],
  payments: ["Get paid", "Add your UPI ID, or connect Razorpay."],
  clients: ["Bring your clients", "Each therapist pastes their client list under Clients. You never see it."],
  address: ["Use your own web address", "Show your page at an address you own."],
  companies: ["Offer it to a company", "An employer pays for its staff's sessions."],
};

export function Launchpad({ p }: { p: Schemas["PracticeItemOut"] }) {
  const { data, error } = useFetch<Schemas["LaunchpadOut"]>(`/owner/practices/${p.id}/launchpad`);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return null;
  const ready = data.done === data.total;
  const next = data.steps.find((s) => !s.done && !s.waiting && !s.optional);
  const left = data.steps.filter((s) => !s.done);
  if (ready && !left.length) return null;
  return (
    <Card><CardHeader><CardTitle className="text-lg">{ready ? `${p.name} is online` : `Take ${p.name} online`}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {!ready && <div className="space-y-1"><p>{data.done} of {data.total} steps done</p>
        <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label="Steps done" aria-valuemin={0} aria-valuemax={data.total} aria-valuenow={data.done}><div className="h-2 rounded-full bg-primary" style={{ width: `${(data.done / data.total) * 100}%` }} /></div></div>}
      {ready && <p className="text-muted-foreground">Clients can find you, book and pay. Two more things you can do:</p>}
      <ol className="divide-y">{(ready ? left : data.steps).map((s) => {
        const [title, todo, waiting] = TEXT[s.key];
        return <li key={s.key} className="flex flex-wrap items-center gap-3 py-3">
          {s.done ? <Check className="h-5 w-5 shrink-0 text-emerald-600" aria-hidden /> : s.waiting ? <Clock className="h-5 w-5 shrink-0 text-amber-700" aria-hidden /> : <Circle className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden />}
          <span className="min-w-0 flex-1 basis-52"><span className={s.done ? "text-muted-foreground" : "font-medium"}>{title}</span>{s.done ? <span className="sr-only"> (done)</span> : <span className="block text-muted-foreground">{s.optional && "Optional. "}{s.waiting ? waiting : todo}</span>}</span>
          {!s.done && s.link && <Button variant={s === next ? "default" : "outline"} asChild><Link to={s.link} aria-label={`Start: ${title}`}>Start</Link></Button>}</li>;
      })}</ol>
    </CardContent></Card>
  );
}
