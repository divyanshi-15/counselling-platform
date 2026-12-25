import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Mic, MicOff, MonitorUp, PhoneOff, Video, VideoOff } from "lucide-react";
import type { components } from "@/api/schema";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { PageHeader } from "@/components/PageHeader";
import { ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useCall, useMedia } from "@/lib/useCall";
import { useFetch } from "@/lib/useFetch";
import { useRecorder } from "@/lib/useRecorder";
import { cn } from "@/lib/utils";
import { fmt, RequireClient } from "./client/common";
import { RequireTherapist } from "./therapist/common";
import { Intake, Notes, saveNotes, type Draft } from "./therapist/SessionParts";

type Info = components["schemas"]["CallOut"];
type Role = "client" | "therapist";

export function Picture({ stream, muted, label, className }: { stream: MediaStream | null; muted?: boolean; label: string; className?: string }) {
  const el = useRef<HTMLVideoElement>(null);
  useEffect(() => { if (el.current && el.current.srcObject !== stream) el.current.srcObject = stream; }, [stream]);
  return <video ref={el} autoPlay playsInline muted={muted} aria-label={label} className={cn("bg-black object-cover", className)} />;
}

function Clock({ since }: { since: number }) {
  const [now, setNow] = useState(since);
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  const s = Math.max(0, Math.floor((now - since) / 1000));
  return <span className="tabular-nums">{String(Math.floor(s / 60)).padStart(2, "0")}:{String(s % 60).padStart(2, "0")}</span>;
}

export function Consent({ info, onDone }: { info: { consent_title: string; consent_text: string }; onDone: () => void }) {
  const t = useT();
  const [ok, setOk] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const agree = () => api("/client/consents", { method: "POST", json: { kind: "online_sessions", granted: true } }).then(onDone).catch(setError);
  return (
    <Card><CardHeader><CardTitle>{info.consent_title}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
      <p>{info.consent_text}</p>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={ok} onChange={(e) => setOk(e.target.checked)} />{t("callAgree")}</label>
      {error != null && <ErrorMsg error={error} />}
      <Button disabled={!ok} onClick={() => void agree()}>{t("callContinue")}</Button>
    </CardContent></Card>
  );
}

function CallRoom({ info, role }: { info: Info; role: Role }) {
  const t = useT();
  const media = useMedia();
  const [notes, setNotes] = useState(info.note_taker ?? "");
  const call = useCall(info, role, media.stream, useCallback((s: string) => setNotes(s), []));
  const [error, setError] = useState<unknown>(null);
  const [startedAt, setStartedAt] = useState(0);
  const recorder = useRecorder(info.booking_id, role === "therapist" && notes === "recording" && call.phase === "live", media.stream, call.remote);
  const { open, stop } = media;
  useEffect(() => { void open(); }, [open]);
  useEffect(() => { if (call.phase === "live") setStartedAt((s) => s || Date.now()); }, [call.phase]);
  useEffect(() => { if (["ended", "replaced", "refused"].includes(call.phase)) stop(); }, [call.phase, stop]);

  const noteTaker = (path: string, json?: unknown) => api<{ status: string }>(`/bookings/${info.booking_id}/note-taker/${path}`, { method: "POST", ...(json ? { json } : {}) })
    .then((r) => setNotes(r.status)).catch(setError);
  async function stopNotes() { setError(null); try { await recorder.finish(); } catch (e) { setError(e); } }
  const draft = useRef<Draft>({ text: "", source: "typed", dirty: false });
  const [unsaved, setUnsaved] = useState(false);
  const over = ["ended", "replaced", "refused"].includes(call.phase);
  const keepNotes = useCallback(async () => {
    const d = draft.current;
    if (!d.dirty || !d.text.trim()) return;
    try { await saveNotes(String(info.booking_id), d); if (draft.current.text === d.text) draft.current = { ...d, dirty: false }; setUnsaved(false); } catch { setUnsaved(true); }
  }, [info.booking_id]);
  useEffect(() => { if (over && role === "therapist") void keepNotes(); }, [over, role, keepNotes]);  // however it ended
  async function endCall() { await keepNotes(); if (notes === "recording") await stopNotes(); call.end(); }
  const home = role === "client" ? "/client" : `/therapist/bookings/${info.booking_id}`;

  if (call.phase === "ended" || call.phase === "replaced" || call.phase === "refused") return (
    <Card><CardContent className="space-y-3 pt-6">
      <p role="status" className="font-medium">{call.phase === "ended" ? t("callEnded") : call.phase === "replaced" ? t("callReplaced") : call.reason || t("callFailed")}</p>
      {unsaved && <div className="space-y-2 rounded-lg border border-amber-400 p-3"><p role="alert" className="text-sm font-medium">Your notes could not be saved yet. They are still here.</p><Notes bookingId={String(info.booking_id)} draft={draft} /></div>}
      {call.phase === "ended" && role === "therapist" && !unsaved && <p className="text-sm text-muted-foreground">Your notes{notes && notes !== "declined" ? " and the note-taker's draft" : ""} are on the session page.</p>}
      <div className="flex flex-wrap gap-2">
        <Button asChild><Link to={home}>{role === "client" ? t("moveBack") : "Open session page"}</Link></Button>
        {call.phase !== "ended" && <Button variant="outline" onClick={() => location.reload()}>{t("callAgain")}</Button>}
      </div>
    </CardContent></Card>
  );

  const joined = call.phase !== "idle";
  const otherHere = role === "client" ? call.room.therapist : call.room.client;
  const status = call.phase === "connecting" ? t("callConnecting") : call.phase === "live"
    ? (call.link === "connected" ? "" : call.link === "failed" ? t("callLinkFailed") : t("callConnecting"))
    : role === "client" ? (otherHere ? t("callWaitAdmit") : t("callWaitTherapist").replace("{name}", info.other_name))
    : otherHere ? `${info.other_name} is in the waiting room.` : `Waiting for ${info.other_name} to join.`;

  return (
    <div className={cn("grid gap-4", role === "therapist" && joined && "lg:grid-cols-[minmax(0,1fr)_22rem]")}>
      <div className="space-y-3">
        <div className="relative aspect-video w-full overflow-hidden rounded-lg bg-black">
          {call.phase === "live"
            ? <Picture stream={call.remote} label={info.other_name} className="h-full w-full object-contain" />
            : <Picture stream={media.stream} muted label={t("callYou")} className="h-full w-full -scale-x-100" />}
          {call.phase === "live" && <Picture stream={media.stream} muted label={t("callYou")} className="absolute bottom-3 right-3 aspect-video w-28 -scale-x-100 rounded border-2 border-white/70 sm:w-44" />}
          {joined && status && <p role="status" className="absolute inset-x-0 top-0 bg-black/70 px-3 py-2 text-center text-sm text-white">{status}</p>}
          {notes === "recording" && <p className="absolute bottom-3 left-3 flex items-center gap-2 rounded-full bg-black/70 px-3 py-1 text-xs text-white"><span className="h-2 w-2 rounded-full bg-red-500" />{t("noteOn")}</p>}
        </div>
        {media.problem && <p role="alert" className="rounded-md border border-amber-400 bg-amber-50 p-3 text-sm text-amber-900">{t(media.problem === "blocked" ? "callBlocked" : "callNoCamera")}</p>}
        <div className="flex flex-wrap items-center justify-center gap-2">
          <Button variant="outline" aria-pressed={media.mic} disabled={!media.stream} onClick={() => media.toggle("audio")}>{media.mic ? <Mic className="mr-2 h-4 w-4" /> : <MicOff className="mr-2 h-4 w-4" />}{t(media.mic ? "callMute" : "callUnmute")}</Button>
          <Button variant="outline" aria-pressed={media.cam} disabled={!media.stream?.getVideoTracks().length} onClick={() => media.toggle("video")}>{media.cam ? <Video className="mr-2 h-4 w-4" /> : <VideoOff className="mr-2 h-4 w-4" />}{t(media.cam ? "callCamOff" : "callCamOn")}</Button>
          {!joined && <Button disabled={!media.stream && !media.problem} onClick={call.join}>{t("callJoin")}</Button>}
          {call.phase === "live" && "getDisplayMedia" in (navigator.mediaDevices ?? {}) && <Button variant="outline" onClick={() => void call.share()}><MonitorUp className="mr-2 h-4 w-4" />{t(call.sharing ? "callShareStop" : "callShare")}</Button>}
          {role === "therapist" && call.phase === "waiting" && call.room.client && !call.room.admitted && <Button onClick={call.admit}>Admit {info.other_name}</Button>}
          {joined && role === "client" && <Button variant="outline" onClick={call.leave}><PhoneOff className="mr-2 h-4 w-4" />{t("callLeave")}</Button>}
          {joined && role === "therapist" && <ConfirmButton label="End session" question="End the session for both of you?" yes="Yes, end it" no="Not yet" onConfirm={endCall} />}
        </div>
        {call.link === "failed" && <Button variant="outline" onClick={call.retry}>{t("callAgain")}</Button>}
        {call.phase === "live" && startedAt > 0 && <p className="text-center text-sm text-muted-foreground"><Clock since={startedAt} /></p>}
        {role === "client" && notes === "requested" && (
          <Card role="dialog" aria-label={info.note_taker_title} className="border-primary"><CardHeader><CardTitle>{info.note_taker_title}</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
            <p>{info.note_taker_text}</p>
            <div className="flex flex-wrap gap-2"><Button onClick={() => void noteTaker("consent", { granted: true })}>{t("noteYes")}</Button>
              <Button variant="outline" onClick={() => void noteTaker("consent", { granted: false })}>{t("noteNo")}</Button></div>
          </CardContent></Card>
        )}
        {role === "client" && notes === "recording" && <p className="text-center text-sm"><Button variant="outline" onClick={() => void noteTaker("consent", { granted: false })}>{t("noteStop")}</Button></p>}
        {(error ?? recorder.error) != null && <ErrorMsg error={error ?? recorder.error} />}
      </div>
      {role === "therapist" && joined && (
        <aside className="space-y-3" aria-label="Session tools">
          <Card><CardHeader><CardTitle className="flex items-center gap-2">AI note-taker {notes && <Badge>{notes}</Badge>}</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
            {notes === "requested" ? <p>Waiting for {info.other_name} to agree.</p>
              : notes === "recording" ? <><p>Listening. The recording is deleted once it becomes text.</p><Button variant="outline" onClick={() => void stopNotes()}>Stop and draft notes</Button></>
              : ["processing", "ready", "accepted"].includes(notes) ? <p>The draft will be on the session page for you to check.</p>
              : <><p className="text-muted-foreground">{notes === "declined" || notes === "withdrawn" ? `${info.other_name} said no. Nothing is recorded.` : "Drafts notes from the session for you to edit. Your client is asked first."}</p>
                  <Button variant="outline" disabled={call.phase !== "live"} onClick={() => void noteTaker("request")}>{notes ? "Ask again" : "Ask to use it"}</Button></>}
          </CardContent></Card>
          <Card><CardHeader><CardTitle>Notes</CardTitle></CardHeader><CardContent><Notes bookingId={String(info.booking_id)} rows={6} draft={draft} /></CardContent></Card>
          <Card><CardHeader><CardTitle>Intake</CardTitle></CardHeader><CardContent className="max-h-64 overflow-y-auto"><Intake bookingId={String(info.booking_id)} /></CardContent></Card>
          <Button variant="outline" asChild><Link to={`/therapist/clients/${info.client_id}`} target="_blank">Open client file</Link></Button>
        </aside>
      )}
    </div>
  );
}

function Body({ role }: { role: Role }) {
  const t = useT();
  const { bookingId } = useParams();
  const { data, error, loading, reload } = useFetch<Info>(`/bookings/${bookingId}/call`);
  const opensAt = data?.opens_at;
  useEffect(() => {  // the page opens the room by itself when it is time
    if (!opensAt) return;
    const wait = new Date(opensAt).getTime() - Date.now();
    if (wait <= 0 || wait > 24 * 3600e3) return;
    const timer = setTimeout(reload, wait + 500);
    return () => clearTimeout(timer);
  }, [opensAt]); // eslint-disable-line react-hooks/exhaustive-deps
  if (loading && !data) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4">
      <PageHeader title={t("callTitle").replace("{name}", data.other_name)} />
      <p className="text-sm text-muted-foreground">{fmt(data.starts_at)}</p>
      {!data.is_open ? <p role="status">{new Date(data.opens_at) > new Date() ? `${t("callOpens")} ${fmt(data.opens_at)}.` : t("callClosed")}</p>
        : data.needs_consent ? <Consent info={data} onDone={reload} /> : <CallRoom info={data} role={role} />}
    </div>
  );
}

export function ClientCall() { return <RequireClient><Body role="client" /></RequireClient>; }
export function TherapistCall() { return <RequireTherapist><Body role="therapist" /></RequireTherapist>; }
