import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useLang, useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "@/pages/client/common";

type Wait = Schemas["WaitOut"];
export const PARTS = ["morning", "afternoon", "evening"] as const;
/** 0 is Monday, as on the server. */
export const dayName = (d: number, lang = "en") => new Date(Date.UTC(2024, 0, 1 + d)).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { weekday: "short", timeZone: "UTC" });

/** No time that suits? Ask to be told when one opens up. */
export function Waitlist({ therapistId }: { therapistId: string }) {
  const t = useT();
  const lang = useLang();
  const { data, reload } = useFetch<Wait>(`/therapists/${therapistId}/waitlist`);
  const [open, setOpen] = useState(false);
  const [days, setDays] = useState<number[]>([]);
  const [parts, setParts] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  if (!data) return null;
  const flip = <T,>(list: T[], v: T) => list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
  const save = (method: "PUT" | "DELETE") => { setError(null); void api(`/therapists/${therapistId}/waitlist`, { method, ...(method === "PUT" ? { json: { days, parts } } : {}) }).then(() => { setOpen(false); reload(); }).catch(setError); };
  const start = () => { setDays(data.days ?? []); setParts(data.parts ?? []); setOpen(true); };
  return (
    <section className="space-y-3 rounded-lg border bg-card p-4 text-sm"><h2 className="text-lg font-semibold">{t("wlTitle")}</h2>
      {data.waiting && !open && <p role="status">{t("wlOn")} {data.days?.length ? data.days.map((d) => dayName(d, lang)).join(", ") : t("wlAnyDay")} · {data.parts?.length ? data.parts.map((p) => t(`wl_${p}` as Key)).join(", ") : t("wlAnyTime")}</p>}
      {!data.waiting && !open && <p className="text-muted-foreground">{t("wlHint")}</p>}
      {open && <div className="space-y-3">
        <fieldset className="flex flex-wrap gap-3"><legend className="mb-1 font-medium">{t("wlDays")}</legend>{[0, 1, 2, 3, 4, 5, 6].map((d) => <label key={d} className="flex items-center gap-1"><input type="checkbox" checked={days.includes(d)} onChange={() => setDays(flip(days, d))} />{dayName(d, lang)}</label>)}</fieldset>
        <fieldset className="flex flex-wrap gap-3"><legend className="mb-1 font-medium">{t("wlTimes")}</legend>{PARTS.map((p) => <label key={p} className="flex items-center gap-1"><input type="checkbox" checked={parts.includes(p)} onChange={() => setParts(flip(parts, p))} />{t(`wl_${p}` as Key)}</label>)}</fieldset></div>}
      <div className="flex flex-wrap gap-2">{open ? <><Button onClick={() => save("PUT")}>{t("wlSave")}</Button><Button variant="ghost" onClick={() => setOpen(false)}>{t("back2")}</Button></>
        : <Button variant="outline" onClick={start}>{t(data.waiting ? "wlChange" : "wlJoin")}</Button>}
        {data.waiting && !open && <Button variant="ghost" onClick={() => save("DELETE")}>{t("wlLeave")}</Button>}</div>
      {error != null && <ErrorMsg error={error} />}</section>
  );
}
