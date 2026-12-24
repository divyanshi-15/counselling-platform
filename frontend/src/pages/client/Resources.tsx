import { PageHeader } from "@/components/PageHeader";
import { ResourceList } from "@/components/Resources";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { RequireClient, type Schemas } from "./common";

function Body() {
  const t = useT();
  const mine = useFetch<Schemas["ResourcesOut"]>("/client/resources");
  const all = useFetch<Schemas["ResourcesOut"]>("/resources");
  if (mine.loading) return <Loading />;
  if (mine.error != null || !mine.data) return <ErrorMsg error={mine.error} />;
  const seen = new Set(mine.data.items.map((r) => r.id));
  const others = all.data?.items.filter((r) => !seen.has(r.id)) ?? [];
  return (
    <div className="space-y-6"><PageHeader title={t("rsTitle")} />
      <section className="space-y-3"><h2 className="text-lg font-semibold">{t("rsMine")}</h2>{mine.data.items.length ? <ResourceList items={mine.data.items} /> : <Empty>{t("rsNone")}</Empty>}</section>
      {others.length > 0 && <section className="space-y-3"><h2 className="text-lg font-semibold">{t("rsAll")}</h2><ResourceList items={others} /></section>}
    </div>
  );
}
export default function Resources() { return <RequireClient><Body /></RequireClient>; }
