import { NameWithAvatar } from "@/components/Avatar";
import { PageHeader } from "@/components/PageHeader";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { api } from "@/lib/api";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useFetch } from "@/lib/useFetch";
import { useT, type Key } from "@/lib/i18n";
import { fmt, RequireClient, type Schemas } from "./common";
import { JourneyCard } from "./Skills";

type Dash = Schemas["ClientDashboardOut"];

function SkillSpace() {
  const t = useT();
  const journeys = useFetch<Schemas["ClientJourneysOut"]>("/client/journeys");
  const tiles: [Key, Key, string][] = [
    ["sesTitle", "sesHint", "/client/sessions"], ["payTitle", "payHint", "/client/invoices"], ["msgTitle", "msgHint", "/client/messages"], ["scrTitle", "scrHint", "/client/screening"], ["checkin", "checkinHint", "/client/check-in"], ["journal", "journalHint", "/client/journal"],
    ["journeys", "journeysHint", "/client/journeys"], ["insights", "insightsHint", "/client/insights"],
    ["reminders", "remindersHint", "/client/reminders"]];
  return (
    <section className="space-y-3" aria-label={t("space")}>
      <h2 className="text-lg font-semibold">{t("space")}</h2>
      {journeys.data?.items[0] && <JourneyCard j={journeys.data.items[0]} onChange={journeys.reload} />}
      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
        {tiles.map(([title, hint, to]) => (
          <Card key={to}><CardContent className="space-y-2 pt-4">
            <p className="font-medium">{t(title)}</p><p className="text-sm text-muted-foreground">{t(hint)}</p>
            <Button variant="outline" asChild><Link to={to}>{t("open")}</Link></Button>
          </CardContent></Card>
        ))}
      </div>
    </section>
  );
}

function Body() {
  const t = useT();
  const { data, error, loading, reload } = useFetch<Dash>("/client/dashboard");
  if (loading) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-6">
      <PageHeader title={t("dashTitle")} />
      <div className="grid gap-3 md:grid-cols-2">
        <Card><CardHeader><CardTitle>{t("dashPractice")}</CardTitle></CardHeader><CardContent className="text-sm">
          {data.practice ? <Link className="underline" to={`/p/${data.practice.slug}`}>{data.practice.name}</Link>
            : <Empty>{t("dashNoPractice")} <Link className="underline" to="/directory?tab=practices">{t("dashBrowse")}</Link></Empty>}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>{t("dashTherapist")}</CardTitle></CardHeader><CardContent className="space-y-1 text-sm">
          {data.therapist ? <><NameWithAvatar name={data.therapist.name}><span className="font-medium">{data.therapist.name}</span></NameWithAvatar><p className="text-muted-foreground">{data.therapist.bio}</p></>
            : <p className="text-muted-foreground">{t("dashNoTherapist")}</p>}
        </CardContent></Card>
      </div>
      <Card><CardHeader><CardTitle>{t("dashUpcoming")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
        {data.upcoming_session ? (
          <>
            <p>{fmt(data.upcoming_session.starts_at)} – {fmt(data.upcoming_session.ends_at)}</p>
            <div className="flex flex-wrap gap-2">
              <Button asChild><Link to={`/client/session/${data.upcoming_session.id}`}>{t("dashJoin")}</Link></Button>
              <Button variant="outline" asChild><Link to={`/client/intake/${data.upcoming_session.id}`}>{t("dashIntake")}</Link></Button>
              {data.upcoming_session.can_change && data.therapist && <Button variant="outline" asChild><Link to={`/client/book/${data.therapist.id}?move=${data.upcoming_session.id}`}>{t("moveSession")}</Link></Button>}
              {data.upcoming_session.can_change && <ConfirmButton label={t("cancelSession")} question={t("cancelAsk")} yes={t("cancelYes")} no={t("cancelNo")}
                onConfirm={() => api(`/bookings/${data.upcoming_session!.id}/cancel`, { method: "POST" }).then(reload)} />}
            </div>
            {!data.upcoming_session.can_change && <p className="text-muted-foreground">{t("changeLate")}</p>}
          </>
        ) : <p className="text-muted-foreground">{t("dashNoUpcoming")}</p>}
      </CardContent></Card>
      <Card><CardHeader><CardTitle>{t("dashDump")}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
        <p className="text-muted-foreground">{t("dashDumpHint")}</p>
        <Button variant="outline" asChild><Link to="/client/brain-dump">{t("dashDumpOpen")}</Link></Button>
      </CardContent></Card>
      <SkillSpace />
      <section>
        <h2 className="mb-2 text-lg font-semibold">{t("dashExercises")}</h2>
        {data.approved_exercises.length === 0 ? <Empty>{t("dashNoExercises")}</Empty> : (
          <div className="grid gap-3 md:grid-cols-2">
            {data.approved_exercises.map((e) => (
              <Card key={e.assignment_id}><CardContent className="flex items-center justify-between gap-2 pt-4">
                <div><p className="font-medium">{e.title}</p><p className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"><Badge>{t(e.status === "completed" ? "hwDone" : "hwOpen")}</Badge>{e.due_on && e.status !== "completed" && <span>{t("dueBy")} {new Date(e.due_on).toLocaleDateString([], { dateStyle: "medium" })}</span>}{e.feedback && <span>{t("hwFeedbackNew")}</span>}</p></div>
                <Button variant="outline" asChild><Link to={`/client/exercise/${e.assignment_id}`}>{t("open")}</Link></Button>
              </CardContent></Card>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export default function ClientDashboard() { return <RequireClient><Body /></RequireClient>; }
