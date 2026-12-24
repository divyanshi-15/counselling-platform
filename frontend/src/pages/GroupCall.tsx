import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Mic, MicOff, PhoneOff, Video, VideoOff } from "lucide-react";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { PageHeader } from "@/components/PageHeader";
import { ErrorMsg, Loading } from "@/components/states";
import { useT } from "@/lib/i18n";
import { useMedia } from "@/lib/useCall";
import { useFetch } from "@/lib/useFetch";
import { useGroupCall } from "@/lib/useGroupCall";
import { Consent, Picture } from "./Call";
import { fmt, RequireClient } from "./client/common";
import { RequireTherapist } from "./therapist/common";

type Info = components["schemas"]["GroupCallOut"];
const SMALL = { width: { ideal: 480 }, height: { ideal: 270 }, frameRate: { max: 20 } }; // sent once to every other person

function Room({ info, host }: { info: Info; host: boolean }) {
  const t = useT();
  const media = useMedia(SMALL);
  const call = useGroupCall(info, media.stream);
  const { open, stop } = media;
  const over = ["ended", "replaced", "removed", "refused"].includes(call.phase);
  useEffect(() => { void open(); }, [open]);
  useEffect(() => { if (over) stop(); }, [over, stop]);
  const home = host ? "/therapist/groups" : "/client/groups";
  if (over) return (
    <Card><CardContent className="space-y-3 pt-6"><p role="status" className="font-medium">{call.phase === "ended" ? t("grEnded") : call.phase === "replaced" ? t("callReplaced") : call.phase === "removed" ? t("grRemoved") : call.reason || t("callFailed")}</p>
      <div className="flex gap-2"><Button asChild><Link to={home}>{t("grBack")}</Link></Button>{(call.phase === "refused" || call.phase === "replaced") && <Button variant="outline" onClick={() => location.reload()}>{t("callAgain")}</Button>}</div></CardContent></Card>);
  const joined = call.phase !== "idle";
  const others = call.phase === "live" ? call.people.filter((p) => p.id !== call.me) : [];
  return (
    <div className="space-y-3">
      {joined && call.phase !== "live" && <p role="status" className="rounded-md bg-primary-soft p-3 text-sm">{call.phase === "waiting" ? t("grWait").replace("{n}", String(call.people.length)) : t("callConnecting")}</p>}
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" aria-label={t("grPeople")}>
        <li className="relative overflow-hidden rounded-lg bg-black"><Picture stream={media.stream} muted label={t("callYou")} className="aspect-video w-full -scale-x-100" /><Name>{info.my_name} ({t("callYou")})</Name></li>
        {others.map((p) => <li key={p.id} className="relative overflow-hidden rounded-lg bg-black"><Picture stream={call.streams[p.id] ?? null} label={p.name} className="aspect-video w-full" /><Name>{p.name}{p.host ? ` · ${t("grHost")}` : ""}</Name>
          {host && <div className="absolute right-2 top-2"><ConfirmButton label="Remove" question={`Remove ${p.name} from this meeting? They cannot come back to it.`} yes="Yes, remove" no="No" onConfirm={() => Promise.resolve(call.remove(p.id))} /></div>}</li>)}
      </ul>
      {media.problem && <p role="alert" className="rounded-md border border-amber-400 bg-amber-50 p-3 text-sm text-amber-900">{t(media.problem === "blocked" ? "callBlocked" : "callNoCamera")}</p>}
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Button variant="outline" aria-pressed={media.mic} disabled={!media.stream} onClick={() => media.toggle("audio")}>{media.mic ? <Mic className="mr-2 h-4 w-4" /> : <MicOff className="mr-2 h-4 w-4" />}{t(media.mic ? "callMute" : "callUnmute")}</Button>
        <Button variant="outline" aria-pressed={media.cam} disabled={!media.stream?.getVideoTracks().length} onClick={() => media.toggle("video")}>{media.cam ? <Video className="mr-2 h-4 w-4" /> : <VideoOff className="mr-2 h-4 w-4" />}{t(media.cam ? "callCamOff" : "callCamOn")}</Button>
        {!joined && <Button disabled={!media.stream && !media.problem} onClick={call.join}>{host ? "Open the room" : t("callJoin")}</Button>}
        {joined && <Button variant="outline" onClick={call.leave}><PhoneOff className="mr-2 h-4 w-4" />{t("callLeave")}</Button>}
        {joined && host && <ConfirmButton label="End for everyone" question="End the meeting for everyone?" yes="Yes, end it" no="Not yet" onConfirm={() => Promise.resolve(call.end())} />}
      </div>
      <p className="text-center text-sm text-muted-foreground">{t("grPrivate")}</p>
    </div>
  );
}
const Name = ({ children }: { children: React.ReactNode }) => <span className="absolute bottom-2 left-2 rounded bg-black/70 px-2 py-1 text-xs text-white">{children}</span>;

function Body({ host }: { host: boolean }) {
  const t = useT();
  const { meetingId } = useParams();
  const { data, error, loading, reload } = useFetch<Info>(`/group-meetings/${meetingId}/call`);
  const [now] = useState(() => Date.now());
  if (loading && !data) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4"><PageHeader title={data.title} /><p className="text-sm text-muted-foreground">{fmt(data.starts_at)}</p>
      {!data.is_open ? <p role="status">{new Date(data.opens_at).getTime() > now ? `${t("callOpens")} ${fmt(data.opens_at)}.` : t("callClosed")}</p>
        : data.needs_consent ? <Consent info={data} onDone={reload} /> : <Room info={data} host={host} />}
    </div>
  );
}
export function ClientGroupCall() { return <RequireClient><Body host={false} /></RequireClient>; }
export function TherapistGroupCall() { return <RequireTherapist><Body host /></RequireTherapist>; }
