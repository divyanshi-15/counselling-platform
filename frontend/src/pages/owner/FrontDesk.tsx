import { useState } from "react";
import { ConfirmButton } from "@/components/ConfirmButton";
import { ErrorMsg } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";
import type { Practice } from "./common";

export function FrontDesk({ p }: { p: Practice }) {
  const base = `/owner/practices/${p.id}/front-desk`;
  const { data, error, reload } = useFetch<Schemas["StaffList"]>(base);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<(Schemas["StaffInvited"] & { to: string }) | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  async function invite(to: string) {
    setBusy(true); setFailed(null); setCopied(false);
    try { setSent({ ...(await api<Schemas["StaffInvited"]>(base, { method: "POST", json: { email: to } })), to }); setEmail(""); reload(); } catch (e) { setFailed(e); } finally { setBusy(false); }
  }
  return (
    <Card><CardHeader><CardTitle>Front desk at {p.name}</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      <p className="text-muted-foreground">A receptionist can see who comes when, book, move and cancel sessions, and record payments. They never see notes, messages, scores or what an invoice is for.</p>
      {error != null && <ErrorMsg error={error} />}
      {!!data?.items.length && <ul className="space-y-2">{data.items.map((s) => <li key={s.id} className="flex flex-wrap items-center gap-2 rounded-lg border p-3"><span className="font-medium">{s.name ?? s.email}</span>{s.name && <span className="text-muted-foreground">{s.email}</span>}<Badge>{s.status === "expired" ? "invitation expired" : s.status}</Badge>
        <span className="ml-auto flex flex-wrap gap-2">{s.status !== "active" && <Button variant="ghost" disabled={busy} onClick={() => void invite(s.email)}>New link</Button>}
          <ConfirmButton label="Remove" question={`Remove ${s.name ?? s.email} from the front desk? They are logged out at once.`} yes="Yes, remove" no="Keep" onConfirm={() => api(`${base}/${s.id}`, { method: "DELETE" }).then(reload)} /></span></li>)}</ul>}
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); void invite(email); }}><div className="min-w-56 flex-1 space-y-1"><Label htmlFor={`desk-${p.id}`}>Their email</Label><Input id={`desk-${p.id}`} type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></div><Button disabled={busy}>Invite to front desk</Button></form>
      {failed != null && <ErrorMsg error={failed} />}
      {sent && <div role="status" className="space-y-2 rounded-xl bg-primary-soft p-3"><p>{sent.email_status === "sent" ? `We emailed ${sent.to}. You can also send this link yourself.` : `Send this link to ${sent.to}.`} It works once, for seven days, and is shown only now.</p><p className="break-all font-medium">{sent.link}</p><Button variant="outline" onClick={() => void navigator.clipboard.writeText(sent.link).then(() => setCopied(true))}>{copied ? "Copied" : "Copy link"}</Button></div>}
    </CardContent></Card>
  );
}
