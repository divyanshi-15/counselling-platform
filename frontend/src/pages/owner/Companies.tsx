import { CompanyBills } from "./CompanyBills";
import { useState } from "react";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { monthLabel } from "@/lib/utils";
import type { Schemas } from "../client/common";
import type { Practice } from "./common";

type One = Schemas["ProgrammeOut"];
const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString([], { dateStyle: "medium" });
const iso = (days: number) => new Date(Date.now() + days * 864e5).toLocaleDateString("en-CA");

function NewProgramme({ id, onDone }: { id: number; onDone: () => void }) {
  const [f, setF] = useState(() => ({ company: "", sessions_each: "6", people: "50", price: "", starts_on: iso(0), ends_on: iso(365) }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const field = (k: keyof typeof f, label: string, extra: object = {}) => <div className="space-y-1"><Label htmlFor={`pr-${k}-${id}`}>{label}</Label><Input id={`pr-${k}-${id}`} required value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...extra} /></div>;
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/owner/practices/${id}/programmes`, { method: "POST", json: { ...f, sessions_each: Number(f.sessions_each), people: Number(f.people) } }); onDone(); }
    catch (err) { setError(err); setBusy(false); }
  }
  return (
    <form className="space-y-3 rounded-xl border p-4 text-sm" onSubmit={(e) => void save(e)}>
      <div className="grid gap-3 sm:grid-cols-2">{field("company", "Company name", { minLength: 2, maxLength: 120 })}{field("price", "Price for each session (₹, before tax)", { type: "number", min: 0, step: "0.01" })}
        {field("sessions_each", "Sessions for each person", { type: "number", min: 1, max: 52 })}{field("people", "People who can join (5 or more)", { type: "number", min: 5, max: 10000 })}
        {field("starts_on", "Starts", { type: "date" })}{field("ends_on", "Ends", { type: "date" })}</div>
      {error != null && <ErrorMsg error={error} />}<Button disabled={busy}>Create programme</Button>
    </form>
  );
}

function Programme({ g, reload }: { g: One; reload: () => void }) {
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState("");
  const [error, setError] = useState<unknown>(null);
  const copy = (what: string, text: string) => void navigator.clipboard.writeText(text).then(() => setCopied(what));
  const makeLink = async () => { setError(null); try { setLink((await api<Schemas["ReportLinkOut"]>(`/owner/programmes/${g.id}/report-link`, { method: "POST" })).link); reload(); } catch (e) { setError(e); } };
  return (
    <li className="space-y-3 rounded-xl border p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2"><h3 className="text-base font-semibold">{g.company}</h3><Badge>{g.open ? "open" : "closed"}</Badge><span className="text-muted-foreground">{day(g.starts_on)} to {day(g.ends_on)}</span></div>
      <dl className="grid gap-3 sm:grid-cols-3">{[["People who joined", g.joined_at_least ? `${g.joined_at_least} or more, of ${g.people}` : `Fewer than 5, of ${g.people}`], ["Sessions to bill so far", g.sessions], ["Agreed", `${g.sessions_each} sessions each at ${rupees(g.price)}`]].map(([k, v]) => <div key={k} className="rounded-lg bg-muted p-3"><dt className="text-muted-foreground">{k}</dt><dd className="font-semibold">{v}</dd></div>)}</dl>
      {g.months.length > 0 && <table className="w-full text-left"><thead><tr className="text-muted-foreground"><th className="py-1">Month</th><th>Sessions</th><th className="text-right">To bill, before tax</th></tr></thead><tbody>{g.months.map((m) => <tr key={m.month} className="border-t"><td className="py-1">{monthLabel(m.month)}</td><td>{m.sessions}</td><td className="text-right">{rupees(m.amount)}</td></tr>)}</tbody></table>}
      <CompanyBills id={g.id} />
      {g.open && <p>Give staff this link, or the code <span className="font-mono font-medium">{g.code}</span>: <span className="break-all font-medium">{g.join_link}</span></p>}
      {link && <p className="rounded-xl bg-primary-soft p-3">Send this private report link to the company's HR team. It is shown once: <span className="break-all font-medium">{link}</span></p>}
      {error != null && <ErrorMsg error={error} />}
      <div className="flex flex-wrap gap-2">
        {g.open && <Button variant="outline" onClick={() => copy("join", g.join_link)}>{copied === "join" ? "Copied" : "Copy staff link"}</Button>}
        {link ? <Button variant="outline" onClick={() => copy("report", link)}>{copied === "report" ? "Copied" : "Copy report link"}</Button>
          : g.has_report_link ? <ConfirmButton label="New report link" question="Make a new report link? The one the company has now stops working." yes="Yes, make a new one" no="Keep it" onConfirm={makeLink} />
            : <Button variant="outline" onClick={() => void makeLink()}>Make a report link</Button>}
        {g.open && <ConfirmButton label="Close programme" question="Close this programme? Nobody else can join and new sessions are no longer paid by it. Booked sessions stay paid." yes="Yes, close it" no="Keep it open" onConfirm={() => api(`/owner/programmes/${g.id}/close`, { method: "POST" }).then(reload)} />}
      </div>
    </li>
  );
}

export function Companies({ p }: { p: Practice }) {
  const { data, error, reload } = useFetch<Schemas["ProgrammesOut"]>(`/owner/practices/${p.id}/programmes`);
  const [adding, setAdding] = useState(false);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  return (
    <Card><CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2"><CardTitle>{p.name}</CardTitle><Button variant={adding ? "outline" : "default"} aria-expanded={adding} onClick={() => setAdding(!adding)}>{adding ? "Close" : "Add a company"}</Button></CardHeader><CardContent className="space-y-4">
      {adding && <NewProgramme id={p.id} onDone={() => { setAdding(false); reload(); }} />}
      {data.items.length === 0 ? !adding && <Empty>No companies yet. Agree a price with an employer, then add them here to get a link for their staff.</Empty> : <ul className="space-y-3">{data.items.map((g) => <Programme key={g.id} g={g} reload={reload} />)}</ul>}
      <p className="text-xs text-muted-foreground">Neither you nor the company sees who joined. The number of people is given in steps of five, and only from five up. The company pays you directly, by UPI or bank transfer; Saarthi never holds the money.</p>
    </CardContent></Card>
  );
}
