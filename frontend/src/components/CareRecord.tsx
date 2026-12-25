import { useT } from "@/lib/i18n";
import type { Schemas } from "@/pages/client/common";

const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString([], { dateStyle: "medium" });

/** Exactly what the other person sees, so the client's preview and the shared page cannot differ. */
export function CareRecordView({ r }: { r: Schemas["CareRecord"] }) {
  const t = useT();
  const part = (title: string, body: React.ReactNode) => <section className="space-y-2 border-t pt-4"><h3 className="font-semibold">{title}</h3>{body}</section>;
  const none = <p className="text-muted-foreground">{t("crEmpty")}</p>;
  return (
    <article className="space-y-4 rounded-2xl border bg-card p-5 text-sm">
      <header><h2 className="text-xl font-semibold">{r.name}</h2><p className="text-muted-foreground">{t("crMade").replace("{day}", day(r.made_on))}</p></header>
      {r.words && part(t("crWords"), <p className="whitespace-pre-wrap break-words">{r.words}</p>)}
      {r.sessions && part(t("crSessions"), r.sessions.length ? <ul className="space-y-1">{r.sessions.map((s, i) => <li key={i}>{s.therapist}{s.practice && `, ${s.practice}`}, {t("crCount").replace("{n}", String(s.sessions))} ({s.first === s.last ? day(s.first) : `${day(s.first)} – ${day(s.last)}`})</li>)}</ul> : none)}
      {r.scores && part(t("crScores"), r.scores.length ? <><table className="w-full text-left"><tbody>{r.scores.map((s, i) => <tr key={i} className="border-t first:border-0"><td className="py-1">{day(s.taken_on)}</td><td>{s.name}</td><td className="text-right">{s.total} / {s.highest}</td></tr>)}</tbody></table><p className="text-muted-foreground">{t("crNotDiagnosis")}</p></> : none)}
      {r.mood && part(t("crMood"), r.mood.entries ? <p>{t("crMoodLine").replace("{mood}", String(r.mood.mood)).replace("{sleep}", String(r.mood.sleep_hours)).replace("{n}", String(r.mood.entries))}</p> : none)}
      {r.exercises && part(t("crExercises"), r.exercises.length ? <ul className="list-disc space-y-1 pl-5">{r.exercises.map((e, i) => <li key={i}>{e.title}{e.done && ` (${t("hwDone")})`}</li>)}</ul> : none)}
      <p className="border-t pt-4 text-muted-foreground">{t("crFrom")}</p>
    </article>
  );
}
