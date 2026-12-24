import { useState } from "react";
import { Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useLang, useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { cn } from "@/lib/utils";
import { CrisisBox, type Schemas } from "@/pages/client/common";

export function Stars({ n }: { n: number }) {
  return <span className="inline-flex" role="img" aria-label={`${n} / 5`}>{[1, 2, 3, 4, 5].map((i) => <Star key={i} className={cn("h-4 w-4", i <= n ? "fill-amber-400 text-amber-400" : "text-muted-foreground")} />)}</span>;
}

export function ReviewItems({ items, status = false }: { items: Schemas["ReviewItem"][]; status?: boolean }) {
  const t = useT();
  const lang = useLang();
  return (
    <ul className="grid gap-3 md:grid-cols-2">{items.map((r) => (
      <li key={r.id} className="space-y-1 rounded-xl border bg-card p-4 text-sm"><Stars n={r.stars} />{r.text && <p>{r.text}</p>}
        <p className="text-muted-foreground">{new Date(`${r.month}-01T00:00:00Z`).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { month: "long", year: "numeric", timeZone: "UTC" })}{status && ` · ${t(`rv_${r.status}` as Key)}`}</p></li>))}</ul>
  );
}

export function PublicReviews({ therapistId }: { therapistId: number }) {
  const t = useT();
  const { data } = useFetch<Schemas["ReviewListOut"]>(`/therapists/${therapistId}/reviews`);
  if (!data?.items.length) return null;
  return <section className="space-y-3"><h2 className="text-lg font-semibold">{t("rvTitle")}</h2><p className="text-sm text-muted-foreground">{t("rvPublicHint")}</p><ReviewItems items={data.items} /></section>;
}

/** The client's own review of one therapist, once they have had a session. */
export function MyReview({ therapistId, name }: { therapistId: number; name: string }) {
  const t = useT();
  const { data, reload } = useFetch<Schemas["MyReviewOut"]>(`/therapists/${therapistId}/reviews/mine`);
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ stars: 0, text: "", public: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [crisis, setCrisis] = useState("");
  if (crisis) return <CrisisBox message={crisis} />;
  if (!data?.can_review) return null;
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const r = await api<Schemas["ReviewSavedOut"]>(`/therapists/${therapistId}/reviews/mine`, { method: "PUT", json: f });
      if (r.status === "crisis") { setCrisis(r.message ?? ""); return; }
      setOpen(false); reload();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <Card><CardHeader><CardTitle>{t("rvYours").replace("{name}", name)}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      {!open ? <>{data.stars ? <><Stars n={data.stars} />{data.text && <p>{data.text}</p>}<p className="text-muted-foreground">{t(`rv_${data.status}` as Key)}</p></> : <p className="text-muted-foreground">{t("rvHint")}</p>}
        <div className="flex gap-2"><Button variant="outline" onClick={() => { setF({ stars: data.stars ?? 0, text: data.text ?? "", public: data.status != null && data.status !== "private" }); setOpen(true); }}>{t(data.stars ? "rvChange" : "rvWrite")}</Button>
          {data.stars && <Button variant="ghost" onClick={() => void api(`/therapists/${therapistId}/reviews/mine`, { method: "DELETE" }).then(reload).catch(setError)}>{t("rvDelete")}</Button>}</div></>
      : <form className="space-y-3" onSubmit={(e) => void save(e)}>
        <fieldset className="flex gap-1"><legend className="mb-1 font-medium">{t("rvStars")}</legend>{[1, 2, 3, 4, 5].map((n) => <label key={n} className="cursor-pointer rounded p-1 focus-within:ring-2"><input type="radio" name="stars" className="sr-only" required aria-label={String(n)} checked={f.stars === n} onChange={() => setF({ ...f, stars: n })} /><Star className={cn("h-7 w-7", n <= f.stars ? "fill-amber-400 text-amber-400" : "text-muted-foreground")} /></label>)}</fieldset>
        <div className="space-y-1"><Label htmlFor="rv-text">{t("rvText")}</Label><Textarea id="rv-text" rows={3} maxLength={1500} value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} /></div>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={f.public} onChange={(e) => setF({ ...f, public: e.target.checked })} />{t("rvPublic")}</label>
        <div className="flex gap-2"><Button disabled={busy || !f.stars}>{t("rvSave")}</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>{t("back2")}</Button></div></form>}
      {error != null && <ErrorMsg error={error} />}
    </CardContent></Card>
  );
}
