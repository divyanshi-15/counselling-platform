import { useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { ErrorMsg, Loading } from "@/components/states";
import { RichText } from "@/components/RichText";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./client/common";

export default function Resource() {
  const t = useT();
  const { id } = useParams();
  const { data: r, error, loading } = useFetch<Schemas["ResourceOut"]>(`/resources/${id}`);
  if (loading) return <Loading />;
  if (error != null || !r) return <ErrorMsg error={error} />;
  return (
    <article className="mx-auto max-w-2xl space-y-4" lang={r.language}><h1 className="text-2xl font-semibold">{r.title}</h1><p className="text-muted-foreground">{r.summary}</p><p className="text-sm text-muted-foreground">{r.author}</p>
      {r.body && <RichText text={r.body} />}
      {r.url && <><p className="text-sm">{t("rsLeaving").replace("{site}", new URL(r.url).hostname)}</p><Button asChild><a href={r.url} target="_blank" rel="noopener noreferrer nofollow">{t("rsOpen")}</a></Button></>}
      <p className="border-t pt-4 text-sm text-muted-foreground">{t("rsNote")}</p></article>
  );
}
