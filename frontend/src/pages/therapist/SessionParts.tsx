import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/input";
import { ErrorMsg, Loading } from "@/components/states";
import { ApiError, api } from "@/lib/api";
import { humanKey, plain } from "@/lib/evidence";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./common";

export function Intake({ bookingId }: { bookingId: string }) {
  const resp = useFetch<Schemas["IntakeResponseOut"]>(`/bookings/${bookingId}/intake-response`);
  const form = useFetch<Schemas["IntakeFormOut"]>(`/bookings/${bookingId}/intake-form`);
  if (resp.loading || form.loading) return <Loading />;
  if (resp.error instanceof ApiError && resp.error.status === 404) return <p className="text-sm text-muted-foreground">Intake form not submitted yet.</p>;
  if (resp.error != null || !resp.data) return <ErrorMsg error={resp.error} />;
  const labels = new Map(form.data?.fields.map((f) => [f.id, f.label]));
  return (
    <dl className="space-y-2 text-sm">
      {Object.entries(resp.data.answers).map(([k, v]) => (
        <div key={k}><dt className="text-muted-foreground">{labels.get(k) ?? humanKey(k)}</dt><dd className="whitespace-pre-wrap">{plain(v) || "–"}</dd></div>
      ))}
    </dl>
  );
}

/** What is written but not saved yet. A session room keeps it, so ending the call can save it and never loses it. */
export interface Draft { text: string; source: "typed" | "transcript"; dirty: boolean }

export const saveNotes = (bookingId: string, d: Pick<Draft, "text" | "source">) =>
  api<Schemas["SessionNotesOut"]>(`/bookings/${bookingId}/session-notes`, { method: "PUT", json: { raw_notes: d.text, source: d.source } });

export function Notes({ bookingId, rows = 8, draft }: { bookingId: string; rows?: number; draft?: React.RefObject<Draft> }) {
  const own = useRef<Draft>({ text: "", source: "typed", dirty: false });
  const live = draft ?? own;
  const [text, setTextNow] = useState(() => (draft?.current.dirty ? draft.current.text : ""));
  const [source, setSourceNow] = useState<Draft["source"]>(() => (draft?.current.dirty ? draft.current.source : "typed"));
  const change = (d: Partial<Draft>) => { live.current = { ...live.current, text, source, ...d, dirty: true }; setTextNow(live.current.text); setSourceNow(live.current.source); setSaved(null); };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<Schemas["SessionNotesOut"] | null>(null);
  const existing = useFetch<Schemas["SessionNotesOut"]>(`/bookings/${bookingId}/session-notes`);
  useEffect(() => {
    if (!existing.data || live.current.dirty) return;  // it arrived after the typing began
    setTextNow(existing.data.raw_notes); setSourceNow(existing.data.source === "transcript" ? "transcript" : "typed");
  }, [existing.data, live]);
  useEffect(() => {
    const ask = (e: BeforeUnloadEvent) => { if (live.current.dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [live]);

  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { const r = await saveNotes(bookingId, { text, source }); if (live.current.text === text || !live.current.dirty) live.current = { text, source, dirty: false }; setSaved(r); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={(e) => void save(e)} className="space-y-3">
      <div className="space-y-1">
        <Label htmlFor="notes">Session notes (private to you)</Label>
        <Textarea id="notes" required rows={rows} value={text} onChange={(e) => change({ text: e.target.value })} />
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={source === "transcript"} onChange={(e) => change({ source: e.target.checked ? "transcript" : "typed" })} /> This is a transcript</label>
      {error != null && <ErrorMsg error={error} />}
      {saved?.safety?.flagged && <p role="alert" className="rounded-md border-2 border-red-600 bg-red-50 p-3 text-sm font-medium text-red-800">Risk language detected in these notes. A high-priority alert is pinned on your Today page.</p>}
      {saved && !saved.safety?.flagged && <p role="status" className="text-sm text-muted-foreground">Saved.</p>}
      <Button disabled={busy || !text.trim()}>{busy ? "Saving…" : "Save notes"}</Button>
    </form>
  );
}
