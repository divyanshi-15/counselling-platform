import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

const TYPES = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"];

/** Records both voices for the note-taker (therapist left, client right) and uploads the sound in 10-second pieces, so a closed
 *  tab loses seconds, not the session. Runs only while `on` is true, which the server allows only after the client has agreed. */
export function useRecorder(bookingId: number, on: boolean, mine: MediaStream | null, theirs: MediaStream | null) {
  const [error, setError] = useState<unknown>(null);
  const uploads = useRef<Promise<void>>(Promise.resolve());
  const stopNow = useRef<(() => Promise<void>) | null>(null);

  useEffect(() => {
    if (!on || !mine?.getAudioTracks().length || !theirs?.getAudioTracks().length) return;
    let live = true;
    let halt: (() => Promise<void>) | null = null;
    void (async () => {
      try {
        const { part } = await api<{ part: number }>(`/bookings/${bookingId}/note-taker/part`, { method: "POST" });
        if (!live) return;
        const ctx = new AudioContext();
        const merge = ctx.createChannelMerger(2), out = ctx.createMediaStreamDestination();
        out.channelCount = 2;
        [mine, theirs].forEach((s, side) => ctx.createMediaStreamSource(new MediaStream(s.getAudioTracks())).connect(merge, 0, side));
        merge.connect(out);
        const mimeType = TYPES.find((t) => MediaRecorder.isTypeSupported(t));
        const rec = new MediaRecorder(out.stream, { mimeType, audioBitsPerSecond: 48000 });
        let seq = 0;
        rec.ondataavailable = (e) => {
          if (!e.data.size) return;
          const n = seq++;
          uploads.current = uploads.current.then(async () => {
            for (let attempt = 0; ; attempt++) {
              try {
                await api(`/bookings/${bookingId}/note-taker/audio`, { method: "POST", params: { part, seq: n }, body: e.data, headers: { "Content-Type": "application/octet-stream" } });
                return;
              } catch (err) {
                if (attempt >= 4 || (err as { status?: number }).status === 409) throw err;
                await new Promise((r) => setTimeout(r, 1000 * 2 ** attempt));
              }
            }
          }).catch(setError);
        };
        halt = () => new Promise<void>((done) => {
          if (rec.state === "inactive") { done(); return; }
          rec.onstop = () => { void ctx.close(); done(); };
          rec.stop();
        });
        stopNow.current = halt;
        rec.start(10000);
      } catch (e) { if (live) setError(e); }
    })();
    return () => { live = false; void halt?.(); stopNow.current = null; };
  }, [on, mine, theirs, bookingId]);

  /** Stop, wait for the last pieces to arrive, then ask the server to write the draft. */
  const finish = useCallback(async () => {
    await stopNow.current?.();
    await uploads.current;
    await api(`/bookings/${bookingId}/note-taker/finish`, { method: "POST" });
  }, [bookingId]);
  return { error, finish };
}
