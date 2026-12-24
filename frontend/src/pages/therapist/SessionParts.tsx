import { useEffect, useState } from "react";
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

export function Notes({ bookingId, rows = 8 }: { bookingId: string; rows?: number }) {
  const [text, setText] = useState("");
  const [source, setSource] = useState<"typed" | "transcript">("typed");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<Schemas["SessionNotesOut"] | null>(null);
  const existing = useFetch<Schemas["SessionNotesOut"]>(`/bookings/${bookingId}/session-notes`);
  useEffect(() => { if (existing.data) { setText(existing.data.raw_notes); setSource(existing.data.source === "transcript" ? "transcript" : "typed"); } }, [existing.data]);

  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { setSaved(await api<Schemas["SessionNotesOut"]>(`/bookings/${bookingId}/session-notes`, { method: "PUT", json: { raw_notes: text, source } })); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={(e) => void save(e)} className="space-y-3">
      <div className="space-y-1">
        <Label htmlFor="notes">Session notes (private to you)</Label>
        <Textarea id="notes" required rows={rows} value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={source === "transcript"} onChange={(e) => setSource(e.target.checked ? "transcript" : "typed")} /> This is a transcript</label>
      {error != null && <ErrorMsg error={error} />}
      {saved?.safety?.flagged && <p role="alert" className="rounded-md border-2 border-red-600 bg-red-50 p-3 text-sm font-medium text-red-800">Risk language detected in these notes. A high-priority alert is pinned on your Today page.</p>}
      {saved && !saved.safety?.flagged && <p role="status" className="text-sm text-muted-foreground">Saved.</p>}
      <Button disabled={busy || !text.trim()}>{busy ? "Saving…" : "Save notes"}</Button>
    </form>
  );
}
