import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { rupees } from "@/lib/money";
import { useFetch } from "@/lib/useFetch";
import { fmt, type Schemas } from "@/pages/client/common";

type Group = Schemas["GroupOut"];

export function GroupFacts({ g }: { g: Group }) {
  const t = useT();
  const next = g.meetings.find((m) => !m.cancelled && new Date(m.ends_at) > new Date());
  return (
    <div className="space-y-1 text-sm"><p>{g.description}</p>
      <p className="text-muted-foreground">{g.therapist} · {g.language === "hi" ? "हिन्दी" : "English"} · {g.place ?? t("grOnline")}</p>
      <p>{t("grCount").replace("{n}", String(g.meetings.filter((m) => !m.cancelled).length))}{next && <> · {t("grNext")} {fmt(next.starts_at)}</>} · {g.fee ? rupees(g.fee) : t("grFree")}</p></div>
  );
}

function Join({ g, onCrisis }: { g: Group; onCrisis: (m: string) => void }) {
  const t = useT();
  const nav = useNavigate();
  const [name, setName] = useState("");
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function join(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const r = await api<Schemas["JoinOut"]>(`/groups/${g.id}/join`, { method: "POST", json: { shown_name: name, agree } });
      if (r.status === "crisis") { onCrisis(r.message ?? ""); return; }
      nav(r.invoice_id ? `/client/invoices/${r.invoice_id}` : "/client/groups");
    } catch (err) { setError(err); setBusy(false); }
  }
  return (
    <form className="space-y-3 rounded-md border p-3 text-sm" onSubmit={(e) => void join(e)}>
      <div className="space-y-1"><Label htmlFor={`gn-${g.id}`}>{t("grName")}</Label><Input id={`gn-${g.id}`} required maxLength={30} value={name} onChange={(e) => setName(e.target.value)} /><p className="text-muted-foreground">{t("grNameHint")}</p></div>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" required checked={agree} onChange={(e) => setAgree(e.target.checked)} />{t("grAgree")}</label>
      {error != null && <ErrorMsg error={error} />}
      <Button disabled={busy}>{t("grConfirm")}</Button>
    </form>
  );
}

/** Groups that take new members, for a therapist's or a practice's page. Nothing is shown when there are none. */
export function OpenGroups({ query, exclude = [] }: { query?: Record<string, number>; exclude?: number[] }) {
  const t = useT();
  const { user } = useAuth();
  const { data } = useFetch<Schemas["GroupsOut"]>("/groups", query);
  const [joining, setJoining] = useState(0);
  const [crisis, setCrisis] = useState("");
  const items = data?.items.filter((g) => !exclude.includes(g.id)) ?? [];
  if (crisis) return <p role="alert" className="rounded-md border-2 border-destructive p-4 font-semibold">{crisis}</p>;
  if (!items.length) return null;
  return (
    <section className="space-y-3"><h2 className="text-lg font-semibold">{t("grOpen")}</h2>
      <div className="grid gap-3 md:grid-cols-2">{items.map((g) => (
        <Card key={g.id}><CardHeader><CardTitle>{g.title}</CardTitle></CardHeader><CardContent className="space-y-3"><GroupFacts g={g} />
          {g.spots_left === 0 ? <p className="text-sm text-muted-foreground">{t("grFull")}</p> : joining === g.id ? <Join g={g} onCrisis={setCrisis} />
            : user?.role === "client" ? <Button variant="outline" onClick={() => setJoining(g.id)}>{t("grJoin")} · {t("grSpots").replace("{n}", String(g.spots_left))}</Button>
            : !user && <Button variant="outline" asChild><Link to="/signup">{t("grJoin")} · {t("grSpots").replace("{n}", String(g.spots_left))}</Link></Button>}
        </CardContent></Card>))}</div>
    </section>
  );
}
