import { useState } from "react";
import { CareRecordView } from "@/components/CareRecord";
import { ErrorMsg } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { fragmentToken } from "@/lib/invite";
import type { Schemas } from "./client/common";

/** Someone a client gave their care record to. No account is needed: the link and the PIN are the permission. */
export default function OpenRecord() {
  const [token] = useState(() => fragmentToken("care-record"));
  const [pin, setPin] = useState("");
  const [record, setRecord] = useState<Schemas["CareRecord"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(token ? null : new Error("This page needs the link you were sent."));
  if (record) return <div className="mx-auto max-w-2xl space-y-3"><CareRecordView r={record} /><Button className="print:hidden" variant="outline" onClick={() => window.print()}>Print</Button></div>;
  return (
    <div className="mx-auto max-w-sm"><Card><CardHeader><CardTitle className="text-xl">A shared care record</CardTitle></CardHeader><CardContent>
      <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); setBusy(true); setError(null);
        void api<Schemas["CareRecord"]>("/care-record/open", { method: "POST", json: { token, pin } }).then(setRecord).catch(setError).finally(() => setBusy(false)); }}>
        <p>Someone chose to share this with you. Enter the PIN they gave you. They are told when it is opened.</p>
        <div className="space-y-1"><Label htmlFor="pin">6-digit PIN</Label><Input id="pin" inputMode="numeric" autoComplete="off" required pattern="[0-9]{6}" maxLength={6} value={pin} onChange={(e) => setPin(e.target.value)} /></div>
        {error != null && <ErrorMsg error={error} />}
        <Button className="w-full" disabled={busy || !token}>Open</Button>
        <p className="text-muted-foreground">Five wrong PINs lock the link.</p></form></CardContent></Card></div>
  );
}
