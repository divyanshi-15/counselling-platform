import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";

type Domain = Schemas["SiteDomainOut"];

export function WebAddress({ p }: { p: Schemas["PracticeItemOut"] }) {
  const path = `/owner/practices/${p.id}/domain`;
  const { data, error, reload } = useFetch<Domain>(path);
  const [checked, setChecked] = useState<Domain | null>(null);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const d = checked ?? data;
  async function run(fn: () => Promise<Domain>) {
    setBusy(true); setFailed(null);
    try { setChecked(await fn()); reload(); } catch (e) { setFailed(e); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-3 rounded-md border p-3 text-sm">
      <p className="flex flex-wrap items-center gap-2 font-medium">{p.name}{d.domain && <><span className="break-all font-mono">{d.domain}</span><Badge className={d.live ? "border-emerald-400 text-emerald-800" : ""}>{d.live ? "connected" : "waiting for your records"}</Badge></>}</p>
      {!d.domain ? <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void run(() => api<Domain>(path, { method: "PUT", json: { domain: value } })); }}>
        <div className="space-y-1"><Label htmlFor={`wa-${p.id}`}>An address you already own</Label><Input id={`wa-${p.id}`} required placeholder="mypractice.in" autoCapitalize="none" value={value} onChange={(e) => setValue(e.target.value)} /></div><Button disabled={busy}>Use this address</Button></form>
      : <>
        {!d.ready && <p>Own web addresses are not switched on for this server yet. Your practice page works at its usual address.</p>}
        {d.live && <p>{d.public ? <>Visitors who open <a className="underline" href={`https://${d.domain}`} target="_blank" rel="noopener noreferrer">{d.domain}</a> see your practice page.</> : "Your page will show at this address once your practice is published and verified."}</p>}
        {!d.live && d.records.length > 0 && <><p>Add these records where you bought the address. Changes can take up to a day to spread.</p>
          <div className="overflow-x-auto"><table className="w-full text-left"><thead><tr><th className="pr-3">Type</th><th className="pr-3">Name</th><th className="pr-3">Value</th><th>Found</th></tr></thead><tbody>{d.records.map((r) => <tr key={r.type} className="border-t align-top"><td className="py-2 pr-3">{r.type}</td><td className="break-all py-2 pr-3 font-mono">{r.name}</td><td className="break-all py-2 pr-3 font-mono">{r.data}</td><td className="py-2">{r.ok == null ? "not checked" : r.ok ? "yes" : "no"}</td></tr>)}</tbody></table></div>
          <p className="text-muted-foreground">Remove other A records for this name. If you use Cloudflare, turn its proxy off for it. To use www as well, add a CNAME record for www that points to {d.domain}.</p></>}
        <div className="flex flex-wrap gap-2">{d.ready && <Button variant={d.live ? "outline" : undefined} disabled={busy} onClick={() => void run(() => api<Domain>(`${path}/check`, { method: "POST" }))}>Check records</Button>}
          <ConfirmButton label="Remove address" question="Remove this address? Visitors who use it will no longer reach your page." yes="Yes, remove" no="Keep it" onConfirm={() => run(() => api<Domain>(path, { method: "DELETE" }))} /></div></>}
      {failed != null && <ErrorMsg error={failed} />}
    </div>
  );
}
