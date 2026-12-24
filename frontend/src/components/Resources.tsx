import { Link } from "react-router-dom";
import { ExternalLink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "@/pages/client/common";

type Item = Schemas["ResourceOut"];
export const TOPICS = ["anxiety", "mood", "sleep", "stress", "relationships", "work_study", "grief", "parenting", "general"] as const;

export function ResourceList({ items, children }: { items: Item[]; children?: (r: Item) => React.ReactNode }) {
  const t = useT();
  return (
    <ul className="grid gap-3 md:grid-cols-2">{items.map((r) => (
      <li key={r.id} className="space-y-2 rounded-xl border bg-card p-4 text-sm" lang={r.language}>
        <Link className="font-medium text-primary underline" to={`/resources/${r.id}`}>{r.title}{r.url && <ExternalLink className="ml-1 inline h-3.5 w-3.5" aria-label={t("rsLink")} />}</Link>
        <p>{r.summary}</p><p className="flex flex-wrap items-center gap-2 text-muted-foreground"><Badge>{t(`tp_${r.topic}` as Key)}</Badge>{r.author}</p>
        {children?.(r)}</li>))}</ul>
  );
}

/** Published pieces, for a practice's or therapist's public page. Nothing is shown when there are none. */
export function PublicResources({ query }: { query: Record<string, number> }) {
  const t = useT();
  const { data } = useFetch<Schemas["ResourcesOut"]>("/resources", query);
  if (!data?.items.length) return null;
  return <section className="space-y-3"><h2 className="text-lg font-semibold">{t("rsPublic")}</h2><ResourceList items={data.items} /></section>;
}
