import { useCallback, useEffect, useRef, useState } from "react";
import type { components } from "@/api/schema";

type CallInfo = components["schemas"]["CallOut"];
export type CallPhase = "idle" | "connecting" | "waiting" | "live" | "ended" | "replaced" | "refused";
export type RoomState = { therapist: boolean; client: boolean; admitted: boolean };
type Wire = { type: "state"; pair: string } & RoomState | { type: "signal"; data: Signal } | { type: "ended" } | { type: "replaced" } | { type: "note_taker"; status: string };
type Signal = { pair: string; sdp?: RTCSessionDescriptionInit; ice?: RTCIceCandidateInit };

const EMPTY: RoomState = { therapist: false, client: false, admitted: false };

const HD = { width: { ideal: 1280 }, height: { ideal: 720 } };

/** Camera and microphone. `video` must not change between renders. A missing or blocked camera still leaves an audio call. */
export function useMedia(video: MediaTrackConstraints = HD) {
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [problem, setProblem] = useState<"blocked" | "noCamera" | null>(null);
  const [mic, setMic] = useState(true);
  const [cam, setCam] = useState(true);
  const held = useRef<MediaStream | null>(null);

  const open = useCallback(async () => {
    held.current?.getTracks().forEach((t) => t.stop());
    const audio = { echoCancellation: true, noiseSuppression: true };
    let s: MediaStream | null = null;
    try { s = await navigator.mediaDevices.getUserMedia({ audio, video }); setProblem(null); }
    catch {
      try { s = await navigator.mediaDevices.getUserMedia({ audio }); setProblem("noCamera"); }
      catch { setProblem("blocked"); }
    }
    held.current = s;
    setStream(s); setMic(true); setCam(!!s?.getVideoTracks().length);
  }, [video]);
  const stop = useCallback(() => { held.current?.getTracks().forEach((t) => t.stop()); held.current = null; setStream(null); }, []);
  useEffect(() => stop, [stop]);
  const toggle = useCallback((kind: "audio" | "video") => {
    const tracks = (kind === "audio" ? held.current?.getAudioTracks() : held.current?.getVideoTracks()) ?? [];
    tracks.forEach((t) => { t.enabled = !t.enabled; });
    if (tracks[0]) (kind === "audio" ? setMic : setCam)(tracks[0].enabled);
  }, []);
  return { stream, problem, mic, cam, open, stop, toggle };
}

/** One call: a WebSocket for introductions, then a direct connection between the two browsers. The therapist's side always
 *  makes the offer, and makes a fresh one whenever either browser reconnects, so the two sides can never offer at once. */
export function useCall(info: CallInfo, role: "client" | "therapist", local: MediaStream | null, onNoteTaker: (status: string) => void) {
  const [phase, setPhase] = useState<CallPhase>("idle");
  const [reason, setReason] = useState("");
  const [room, setRoom] = useState<RoomState>(EMPTY);
  const [remote, setRemote] = useState<MediaStream | null>(null);
  const [link, setLink] = useState<RTCPeerConnectionState>("new");
  const [sharing, setSharing] = useState(false);
  const ws = useRef<WebSocket | null>(null);
  const pc = useRef<RTCPeerConnection | null>(null);
  const pair = useRef("");
  const early = useRef<RTCIceCandidateInit[]>([]);
  const screen = useRef<MediaStream | null>(null);
  const wanted = useRef(false);
  const tries = useRef(0);
  const heard = useRef(onNoteTaker);
  useEffect(() => { heard.current = onNoteTaker; }, [onNoteTaker]);

  // a camera or microphone that becomes ready (or changes) during the call is added to it
  useEffect(() => {
    pc.current?.getTransceivers().forEach((t) => {
      const track = t.receiver.track.kind === "audio" ? local?.getAudioTracks()[0] : screen.current?.getVideoTracks()[0] ?? local?.getVideoTracks()[0];
      if (track && t.sender.track !== track) void t.sender.replaceTrack(track);
    });
  }, [local]);

  const send = useCallback((m: unknown) => { if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify(m)); }, []);

  const dropPeer = useCallback(() => {
    pc.current?.close(); pc.current = null; early.current = [];
    setRemote(null); setLink("new");
  }, []);

  const newPeer = useCallback((id: string) => {
    dropPeer();
    pair.current = id;
    const p = new RTCPeerConnection({ iceServers: info.ice_servers.map((s) => ({ urls: s.urls, username: s.username ?? undefined, credential: s.credential ?? undefined })) });
    pc.current = p;
    const incoming = new MediaStream();
    p.ontrack = (e) => { incoming.addTrack(e.track); setRemote(new MediaStream(incoming.getTracks())); };
    p.onicecandidate = (e) => { if (e.candidate) send({ type: "signal", data: { pair: id, ice: e.candidate.toJSON() } }); };
    p.onconnectionstatechange = () => { if (pc.current === p) setLink(p.connectionState); };
    return p;
  }, [dropPeer, info.ice_servers, send]);

  const offer = useCallback(async (id: string) => {
    const p = newPeer(id);
    const audio = local?.getAudioTracks()[0], video = screen.current?.getVideoTracks()[0] ?? local?.getVideoTracks()[0];
    p.addTransceiver(audio ?? "audio", { direction: "sendrecv" });
    p.addTransceiver(video ?? "video", { direction: "sendrecv" });
    await p.setLocalDescription();
    send({ type: "signal", data: { pair: id, sdp: p.localDescription } });
  }, [local, newPeer, send]);

  const receive = useCallback(async (s: Signal) => {
    if (s.sdp?.type === "offer") {
      const p = newPeer(s.pair);
      await p.setRemoteDescription(s.sdp);
      const tracks = { audio: local?.getAudioTracks()[0], video: screen.current?.getVideoTracks()[0] ?? local?.getVideoTracks()[0] };
      for (const t of p.getTransceivers()) {
        t.direction = "sendrecv";
        await t.sender.replaceTrack(tracks[t.receiver.track.kind as "audio" | "video"] ?? null);
      }
      await p.setLocalDescription();
      send({ type: "signal", data: { pair: s.pair, sdp: p.localDescription } });
    } else if (s.pair !== pair.current || !pc.current) return;
    else if (s.sdp) await pc.current.setRemoteDescription(s.sdp);
    else if (s.ice) {
      if (pc.current.remoteDescription) await pc.current.addIceCandidate(s.ice);
      else early.current.push(s.ice);
      return;
    }
    for (const c of early.current.splice(0)) await pc.current?.addIceCandidate(c);
  }, [local, newPeer, send]);

  const finish = useCallback((p: CallPhase, why = "") => {
    wanted.current = false;
    ws.current?.close(); ws.current = null;
    screen.current?.getTracks().forEach((t) => t.stop()); screen.current = null; setSharing(false);
    dropPeer(); setRoom(EMPTY); setReason(why); setPhase(p);
  }, [dropPeer]);

  // messages are handled strictly one after another
  const queue = useRef<Promise<void>>(Promise.resolve());
  const onMessage = useCallback((m: Wire) => {
    if (m.type === "ended" || m.type === "replaced") { finish(m.type); return; }
    if (m.type === "note_taker") { heard.current(m.status); return; }
    queue.current = queue.current.then(async () => {
      if (m.type === "signal") { await receive(m.data); return; }
      setRoom({ therapist: m.therapist, client: m.client, admitted: m.admitted });
      const both = m.therapist && m.client && m.admitted;
      setPhase(both ? "live" : "waiting");
      if (!both) { pair.current = ""; dropPeer(); }
      else if (role === "therapist" && pair.current !== m.pair) await offer(m.pair);
    }).catch(() => setLink("failed"));
  }, [dropPeer, finish, offer, receive, role]);

  const handler = useRef(onMessage);
  useEffect(() => { handler.current = onMessage; }, [onMessage]);

  const connect = useRef<() => void>(() => undefined);
  useEffect(() => {
    connect.current = () => {
      const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/bookings/${info.booking_id}/call`);
      ws.current = s;
      s.onopen = () => { tries.current = 0; };
      s.onmessage = (e) => handler.current(JSON.parse(String(e.data)) as Wire);
      s.onclose = (e) => {
        if (ws.current !== s || !wanted.current) return;
        if (e.code >= 4400) { finish("refused", e.reason); return; }
        if (tries.current++ > 8) { finish("refused", e.reason); return; }
        setPhase("connecting");
        setTimeout(() => { if (wanted.current && ws.current === s) connect.current(); }, Math.min(1000 * 2 ** tries.current, 15000));
      };
    };
  }, [finish, info.booking_id]);

  const join = useCallback(() => { wanted.current = true; tries.current = 0; pair.current = ""; setPhase("connecting"); connect.current(); }, []);
  useEffect(() => {
    const t = setInterval(() => send({ type: "ping" }), 10000);
    return () => clearInterval(t);
  }, [send]);
  useEffect(() => () => { wanted.current = false; ws.current?.close(); pc.current?.close(); screen.current?.getTracks().forEach((t) => t.stop()); }, []);

  const share = useCallback(async () => {
    const sender = pc.current?.getTransceivers().find((t) => t.receiver.track.kind === "video")?.sender;
    const back = async () => {
      screen.current?.getTracks().forEach((t) => t.stop()); screen.current = null; setSharing(false);
      await pc.current?.getTransceivers().find((t) => t.receiver.track.kind === "video")?.sender.replaceTrack(local?.getVideoTracks()[0] ?? null);
    };
    if (screen.current) { await back(); return; }
    if (!sender) return;
    try {
      const s = await navigator.mediaDevices.getDisplayMedia({ video: true });
      screen.current = s; setSharing(true);
      s.getVideoTracks()[0].onended = () => void back();
      await sender.replaceTrack(s.getVideoTracks()[0]);
    } catch { /* they closed the picker */ }
  }, [local]);

  const retry = useCallback(() => { pair.current = ""; dropPeer(); ws.current?.close(4000); }, [dropPeer]);
  return { phase, reason, room, remote, link, sharing, join, share, retry, leave: () => finish("idle"),
    admit: () => send({ type: "admit" }), hold: () => send({ type: "hold" }), end: () => send({ type: "end" }) };
}
