import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ErrorMsg } from "@/components/states";

/** A two-step button for actions that cannot be undone: the question replaces the button, in place. */
export function ConfirmButton({ label, question, yes, no, onConfirm }: { label: string; question: string; yes: string; no: string; onConfirm: () => Promise<unknown> }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function go() {
    setBusy(true); setError(null);
    try { await onConfirm(); setAsking(false); } catch (e) { setError(e); } finally { setBusy(false); }
  }
  if (!asking) return <Button variant="outline" onClick={() => setAsking(true)}>{label}</Button>;
  return (
    <div role="group" aria-label={question} className="w-full space-y-2 rounded-xl border border-destructive/40 p-3">
      <p className="text-sm">{question}</p>
      {error != null && <ErrorMsg error={error} />}
      <div className="flex flex-wrap gap-2">
        <Button autoFocus disabled={busy} onClick={() => void go()}>{yes}</Button>
        <Button variant="ghost" disabled={busy} onClick={() => { setAsking(false); setError(null); }}>{no}</Button>
      </div>
    </div>
  );
}
