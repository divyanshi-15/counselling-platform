import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { GroupFacts, OpenGroups } from "@/components/Groups";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { fmt, RequireClient, type Schemas } from "./common";

function Body() {
  const t = useT();
  const { data, error, loading, reload } = useFetch<Schemas["MyGroupsOut"]>("/client/groups");
  if (loading && !data) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-6"><PageHeader title={t("grTitle")} subtitle={t("grHint")} />
      {data.items.length === 0 ? <Empty>{t("grNone")}</Empty> : data.items.map(({ group: g, ...mine }) => (
        <Card key={g.id}><CardHeader><CardTitle>{g.title}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm"><GroupFacts g={g} />
          <p>{t("grKnownAs")} <span className="font-medium">{mine.shown_name}</span></p>
          {mine.invoice_status === "due" && <Button asChild><Link to={`/client/invoices/${mine.invoice_id}`}>{t("payNow")}</Link></Button>}
          <ul className="space-y-2">{g.meetings.filter((m) => new Date(m.ends_at) > new Date()).map((m) => (
            <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 border-t pt-2"><span>{fmt(m.starts_at)}</span>
              {m.cancelled ? <Badge>{t("sesCancelled")}</Badge> : !g.place && <Button variant="outline" asChild><Link to={`/client/group-session/${m.id}`}>{t("dashJoin")}</Link></Button>}</li>))}</ul>
          {mine.can_leave && <ConfirmButton label={t("grLeave")} question={t(mine.invoice_status === "paid" ? "grLeavePaid" : "grLeaveAsk")} yes={t("grLeaveYes")} no={t("cancelNo")} onConfirm={() => api(`/groups/${g.id}/leave`, { method: "POST" }).then(reload)} />}
        </CardContent></Card>))}
      <OpenGroups exclude={data.items.map((i) => i.group.id)} />
    </div>
  );
}
export default function Groups() { return <RequireClient><Body /></RequireClient>; }
