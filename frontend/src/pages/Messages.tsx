import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Paperclip } from "lucide-react";
import type { components } from "@/api/schema";
import { Avatar } from "@/components/Avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { cn } from "@/lib/utils";
import { CrisisBox, fmt, RequireClient } from "./client/common";
import { Shell } from "./therapist/common";

type S = components["schemas"];

function Threads({ base }: { base: string }) {
  const t = useT();
  const { data, error, loading } = useFetch<S["ThreadsOut"]>("/messages");
  if (loading) return <Loading />;
  if (error != null || !data) return <ErrorMsg error={error} />;
  return (
    <div className="space-y-4">
      <PageHeader title={t("msgTitle")} />
      {data.items.length === 0 ? <Empty>{base.startsWith("/therapist") ? "Clients appear here once they have booked a session with you." : t("msgNobody")}</Empty> : (
        <ul className="divide-y rounded-xl border bg-card">{data.items.map((p) => (
          <li key={p.user_id}><Link to={`${base}/${p.user_id}`} className="flex items-center gap-3 p-4 hover:bg-primary-soft">
            <Avatar name={p.name} size={36} /><span className="min-w-0 flex-1"><span className="block truncate font-medium">{p.name}</span>
              <span className="text-sm text-muted-foreground">{p.last_at ? fmt(p.last_at) : t("msgNone")}</span></span>
            {!!p.unread && <Badge className="border-primary text-primary">{p.unread} {t("msgNew")}</Badge>}
          </Link></li>
        ))}</ul>
      )}
    </div>
  );
}

function Thread({ id, base, client }: { id: string; base: string; client: boolean }) {
  const t = useT();
  const [thread, setThread] = useState<S["ThreadOut"] | null>(null);
  const [older, setOlder] = useState<S["MessageItem"][]>([]);
  const [moreOlder, setMoreOlder] = useState<boolean | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [crisis, setCrisis] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const key = useRef("");
  const end = useRef<HTMLDivElement>(null);
  const load = useCallback(async () => {
    try {
      const d = await api<S["ThreadOut"]>(`/messages/${id}`);
      setThread(d); setError(null);
      if (d.items.some((m) => !m.mine && !m.read)) await api(`/messages/${id}/read`, { method: "POST" });
    } catch (e) { setError(e); }
  }, [id]);
  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, 15_000);
    return () => clearInterval(timer);
  }, [load]);
  const last = thread?.items[thread.items.length - 1]?.id;
  useEffect(() => { void end.current?.scrollIntoView({ block: "nearest" }); }, [last]); // braces: newer browsers return a promise here

  const choose = (f: File | null) => { setFile(f); key.current = ""; if (!f && picker.current) picker.current.value = ""; };
  async function send(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    key.current ||= crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
    try {
      let r: S["SentOut"];
      if (file) {
        const body = new FormData();
        body.set("key", key.current); body.set("text", text); body.set("file", file);
        r = await api(`/messages/${id}/file`, { method: "POST", body });
      } else r = await api(`/messages/${id}`, { method: "POST", json: { text, key: key.current } });
      key.current = ""; setText(""); choose(null);
      if (r.status === "crisis") { setCrisis(r.message ?? ""); return; }
      await load();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  async function showOlder() {
    const first = (older[0] ?? thread!.items[0]).id;
    try {
      const d = await api<S["ThreadOut"]>(`/messages/${id}`, { params: { before: first } });
      setOlder([...d.items, ...older]); setMoreOlder(d.more);
    } catch (e) { setError(e); }
  }
  if (crisis) return <div className="space-y-4"><CrisisBox message={crisis} /><Button variant="outline" onClick={() => { setCrisis(""); void load(); }}>{t("msgBack")}</Button></div>;
  if (!thread) return error != null ? <ErrorMsg error={error} /> : <Loading />;
  const seen = new Set(thread.items.map((m) => m.id));
  const items = [...older.filter((m) => !seen.has(m.id)), ...thread.items];
  return (
    <div className="space-y-4">
      <p className="text-sm"><Link className="underline" to={base}>{t("msgTitle")}</Link></p>
      <h1 className="flex items-center gap-3 text-2xl font-semibold"><Avatar name={thread.name} size={40} />{thread.name}</h1>
      {client && <p className="rounded-md bg-primary-soft p-3 text-sm">{t("msgNotUrgent")}</p>}
      <div className="max-h-[55vh] space-y-3 overflow-y-auto rounded-xl border bg-card p-4" role="log" aria-label={t("msgTitle")}>
        {(moreOlder ?? thread.more) && <div className="text-center"><Button variant="ghost" onClick={() => void showOlder()}>{t("msgOlder")}</Button></div>}
        {items.length === 0 && <p className="text-sm text-muted-foreground">{t("msgNone")}</p>}
        {items.map((m) => (
          <div key={m.id} className={cn("w-fit max-w-[85%] rounded-2xl px-4 py-2 text-sm", m.mine ? "ml-auto bg-primary text-primary-foreground" : "bg-muted", m.flagged && "border-2 border-red-600")}>
            {m.flagged && <p className="font-semibold text-red-700">Risk language</p>}
            {m.text && <p className="whitespace-pre-wrap break-words">{m.text}</p>}
            {m.file && <a className="flex items-center gap-2 break-all underline" href={`/api/messages/${id}/files/${m.file.id}`} download><Paperclip className="h-4 w-4 shrink-0" />{m.file.name} ({Math.max(1, Math.round(m.file.size / 1024))} KB)</a>}
            <p className={cn("mt-1 text-xs", m.mine ? "" : "text-muted-foreground")}>{fmt(m.created_at)}{m.mine && m.read ? ` · ${t("msgRead")}` : ""}</p>
          </div>
        ))}
        <div ref={end} />
      </div>
      {thread.can_write ? (
        <form onSubmit={(e) => void send(e)} className="space-y-2">
          <Label htmlFor="message">{t("msgWrite")}</Label>
          <Textarea id="message" rows={3} maxLength={4000} required={!file} value={text} onChange={(e) => { setText(e.target.value); key.current = ""; }} />
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <input ref={picker} id="msg-file" type="file" className="sr-only" accept=".pdf,.jpg,.jpeg,.png" onChange={(e) => choose(e.target.files?.[0] ?? null)} />
            <Label htmlFor="msg-file" className="inline-flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2"><Paperclip className="h-4 w-4" />{t("msgFile")}</Label>
            {file && <><span className="break-all">{file.name}</span><Button type="button" variant="ghost" onClick={() => choose(null)}>{t("msgFileRemove")}</Button></>}
          </div>
          {file && file.size > 5 * 1024 * 1024 && <p role="alert" className="text-sm text-destructive">{t("msgFileBig")}</p>}
          {client && <p className="text-sm text-muted-foreground">{t("msgFileHint")}</p>}
          {error != null && <ErrorMsg error={error} />}
          <Button disabled={busy || (!text.trim() && !file) || (!!file && file.size > 5 * 1024 * 1024)}>{t("msgSend")}</Button>
        </form>
      ) : <p className="text-sm text-muted-foreground">{t("msgClosed")}</p>}
    </div>
  );
}

function Body({ base, client }: { base: string; client: boolean }) {
  const { userId } = useParams();
  return userId ? <Thread key={userId} id={userId} base={base} client={client} /> : <Threads base={base} />;
}
export function ClientMessages() { return <RequireClient><Body base="/client/messages" client /></RequireClient>; }
export function TherapistMessages() { return <Shell><Body base="/therapist/messages" client={false} /></Shell>; }
