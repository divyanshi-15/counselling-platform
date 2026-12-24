import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/input";
import { ErrorMsg } from "@/components/states";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { AiBadge, type Schemas } from "./common";

type Draft = Schemas["NoteTakerOut"];
const at = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** The note-taker's draft. Nothing here is a record until the therapist saves it. */
export function NoteDraft({ bookingId, onSaved }: { bookingId: string; onSaved: () => void }) {
  const { data, reload } = useFetch<Draft>(`/bookings/${bookingId}/note-taker`);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const status = data?.status;
  useEffect(() => { if (data?.draft_text) setText(data.draft_text); }, [data?.draft_text]);
  useEffect(() => {
    if (status !== "processing") return;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
  }, [status]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!data || !status || !["processing", "ready", "failed"].includes(status)) return null;

  const transcript = data.transcript ?? [];
  async function accept() {
    setBusy(true); setError(null);
    try { await api(`/bookings/${bookingId}/note-taker/accept`, { method: "POST", json: { text } }); reload(); onSaved(); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  const cite = (lines: number[]) => lines.map((n) => transcript[n]).filter(Boolean).map((l) => at(l.t)).join(", ");
  return (
    <Card className="border-primary/50"><CardHeader><CardTitle className="flex items-center gap-2">Note-taker <AiBadge /></CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
      {status === "processing" && <p role="status">Turning the recording into notes. This can take several minutes; you can leave this page.</p>}
      {data.risk_flag && <p role="alert" className="rounded-md border-2 border-red-600 bg-red-50 p-3 font-medium text-red-800">Risk language was heard in this session. An alert is pinned on your Today page.</p>}
      {data.message && <p>{data.message}</p>}
      {status === "ready" && <>
        {data.draft && (
          <details><summary className="cursor-pointer font-medium">Where each point comes from</summary>
            <ul className="mt-2 list-disc space-y-1 pl-5">{[...data.draft.discussed ?? [], ...data.draft.client_reported ?? [], ...data.draft.agreed ?? []].map((i, n) => <li key={n}>{i.text} <span className="text-muted-foreground">({cite(i.lines)})</span></li>)}</ul></details>
        )}
        <div className="space-y-1"><Label htmlFor="note-draft">Edit, then save as your session note</Label><Textarea id="note-draft" rows={12} value={text} onChange={(e) => setText(e.target.value)} /></div>
        {transcript.length > 0 && (
          <details><summary className="cursor-pointer font-medium">Transcript</summary>
            <ol className="mt-2 max-h-96 space-y-1 overflow-y-auto">{transcript.map((l, n) => <li key={n}><span className="text-muted-foreground">{at(l.t)} {l.who === "client" ? "Client" : "You"}:</span> {l.text}</li>)}</ol></details>
        )}
        <p className="text-muted-foreground">Saving replaces any notes already on this session and deletes the transcript.</p>
        {error != null && <ErrorMsg error={error} />}
      </>}
      <div className="flex flex-wrap gap-2">
        {status === "ready" && <Button disabled={busy || !text.trim()} onClick={() => void accept()}>Save as session note</Button>}
        {status !== "processing" && <ConfirmButton label="Discard" question="Delete this draft and transcript?" yes="Yes, delete" no="Keep it" onConfirm={() => api(`/bookings/${bookingId}/note-taker/discard`, { method: "POST" }).then(reload)} />}
      </div>
    </CardContent></Card>
  );
}
