import { useState } from "react";
import { ErrorMsg } from "@/components/states";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";
import type { Practice } from "./common";

type Rules = Schemas["SafetyRulesOut"];

export function SafetyRules({ p }: { p: Practice }) {
  const { data, error, reload } = useFetch<Rules>(`/owner/practices/${p.id}/safety`);
  const [failed, setFailed] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return null;
  const set = (on: boolean) => { setBusy(true); setFailed(null); api(`/owner/practices/${p.id}/safety`, { method: "PUT", json: { two_step_required: on } }).then(reload).catch(setFailed).finally(() => setBusy(false)); };
  return (
    <Card><CardHeader><CardTitle>Login safety at {p.name}</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
      <label className="flex items-center gap-3 font-medium"><input type="checkbox" checked={data.two_step_required} disabled={busy} onChange={(e) => set(e.target.checked)} />Require two-step login for you and everyone who works here</label>
      <p className="text-muted-foreground">{data.ready} of {data.team} {data.team === 1 ? "person has" : "people have"} it on. When required, the others must turn it on before they can open anything else.</p>
      {failed != null && <ErrorMsg error={failed} />}
    </CardContent></Card>
  );
}
