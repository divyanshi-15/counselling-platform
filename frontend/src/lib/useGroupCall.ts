import { useCallback, useEffect, useRef, useState } from "react";
import type { components } from "@/api/schema";

type Info = components["schemas"]["GroupCallOut"];
export type Person = { id: string; name: string; host: boolean };
export type GroupPhase = "idle" | "connecting" | "waiting" | "live" | "ended" | "replaced" | "removed" | "refused";
type Signal = { sdp?: RTCSessionDescriptionInit; ice?: RTCIceCandidateInit };
type Wire = { type: "you"; id: string } | { type: "state"; open: boolean; people: Person[] } | { type: "signal"; from: string; data: Signal }
  | { type: "ended" } | { type: "replaced" } | { type: "removed" };
type Peer = { pc: RTCPeerConnection; early: RTCIceCandidateInit[]; queue: Promise<void> };

/** A small group call: one direct connection to every other person. Of any two people, the one whose id sorts higher makes the
 *  offer, so the two sides never offer at once. A reconnecting browser gets a new id, which starts its connections afresh. */
export function useGroupCall(info: Info, local: MediaStream | null) {
  const [phase, setPhase] = useState<GroupPhase>("idle");
  const [reason, setReason] = useState("");
  const [me, setMe] = useState("");
  const [people, setPeople] = useState<Person[]>([]);
  const [streams, setStreams] = useState<Record<string, MediaStream>>({});
  const ws = useRef<WebSocket | null>(null);
  const peers = useRef(new Map<string, Peer>());
  const mine = useRef("");
  const media = useRef(local);
  const wanted = useRef(false);
  const tries = useRef(0);

  useEffect(() => {  // a camera that becomes ready during the call is added to every connection
    media.current = local;
    peers.current.forEach(({ pc }) => pc.getTransceivers().forEach((t) => {
      const track = local?.getTracks().find((x) => x.kind === t.receiver.track.kind);
      if (track && t.sender.track !== track) void t.sender.replaceTrack(track);
    }));
  }, [local]);

  const send = useCallback((m: unknown) => { if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify(m)); }, []);
  const drop = useCallback((id: string) => {
    peers.current.get(id)?.pc.close(); peers.current.delete(id);
    setStreams((s) => Object.fromEntries(Object.entries(s).filter(([k]) => k !== id)));
  }, []);
  const dropAll = useCallback(() => { peers.current.forEach((p) => p.pc.close()); peers.current.clear(); setStreams({}); }, []);

  const open = useCallback((id: string): Peer => {
    drop(id);
    const pc = new RTCPeerConnection({ iceServers: info.ice_servers.map((s) => ({ urls: s.urls, username: s.username ?? undefined, credential: s.credential ?? undefined })) });
    const peer: Peer = { pc, early: [], queue: Promise.resolve() };
    peers.current.set(id, peer);
    const incoming = new MediaStream();
    pc.ontrack = (e) => { incoming.addTrack(e.track); setStreams((s) => ({ ...s, [id]: new MediaStream(incoming.getTracks()) })); };
    pc.onicecandidate = (e) => { if (e.candidate) send({ type: "signal", to: id, data: { ice: e.candidate.toJSON() } }); };
    return peer;
  }, [drop, info.ice_servers, send]);

  const offer = useCallback(async (id: string) => {
    const { pc } = open(id);
    for (const kind of ["audio", "video"] as const) pc.addTransceiver(media.current?.getTracks().find((t) => t.kind === kind) ?? kind, { direction: "sendrecv" });
    pc.onconnectionstatechange = () => { if (pc.connectionState === "failed" && peers.current.get(id)?.pc === pc) setTimeout(() => { if (peers.current.get(id)?.pc === pc) void offer(id); }, 2000); };
    await pc.setLocalDescription();
    send({ type: "signal", to: id, data: { sdp: pc.localDescription } });
  }, [open, send]);

  const receive = useCallback((from: string, s: Signal) => {
    const peer = s.sdp?.type === "offer" ? open(from) : peers.current.get(from);
    if (!peer) return;
    const { pc } = peer;
    peer.queue = peer.queue.then(async () => {  // one after another for each person
      if (s.ice) { if (pc.remoteDescription) await pc.addIceCandidate(s.ice); else peer.early.push(s.ice); return; }
      if (!s.sdp) return;
      await pc.setRemoteDescription(s.sdp);
      if (s.sdp.type === "offer") {
        for (const t of pc.getTransceivers()) { t.direction = "sendrecv"; await t.sender.replaceTrack(media.current?.getTracks().find((x) => x.kind === t.receiver.track.kind) ?? null); }
        await pc.setLocalDescription();
        send({ type: "signal", to: from, data: { sdp: pc.localDescription } });
      }
      for (const c of peer.early.splice(0)) await pc.addIceCandidate(c);
    }).catch(() => undefined);
  }, [open, send]);

  const finish = useCallback((p: GroupPhase, why = "") => {
    wanted.current = false; ws.current?.close(); ws.current = null;
    dropAll(); setPeople([]); setReason(why); setPhase(p);
  }, [dropAll]);

  const onMessage = useCallback((m: Wire) => {
    if (m.type === "ended" || m.type === "replaced" || m.type === "removed") { finish(m.type); return; }
    if (m.type === "you") { mine.current = m.id; setMe(m.id); return; }
    if (m.type === "signal") { receive(m.from, m.data); return; }
    setPeople(m.people);
    const live = m.open && m.people.some((p) => p.id === mine.current);
    setPhase(live ? "live" : "waiting");
    if (!live) { dropAll(); return; }
    const others = new Set(m.people.map((p) => p.id).filter((id) => id !== mine.current));
    [...peers.current.keys()].filter((id) => !others.has(id)).forEach(drop);
    others.forEach((id) => { if (!peers.current.has(id) && mine.current > id) void offer(id); });
  }, [drop, dropAll, finish, offer, receive]);

  const handler = useRef(onMessage);
  useEffect(() => { handler.current = onMessage; }, [onMessage]);
  const connect = useRef<() => void>(() => undefined);
  useEffect(() => {
    connect.current = () => {
      const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/group-meetings/${info.meeting_id}/call`);
      ws.current = s;
      s.onmessage = (e) => { tries.current = 0; handler.current(JSON.parse(String(e.data)) as Wire); };
      s.onclose = (e) => {
        if (ws.current !== s || !wanted.current) return;
        if (e.code >= 4400 || tries.current++ > 8) { finish("refused", e.reason); return; }
        setPhase("connecting"); dropAll();
        setTimeout(() => { if (wanted.current && ws.current === s) connect.current(); }, Math.min(1000 * 2 ** tries.current, 15000));
      };
    };
  }, [dropAll, finish, info.meeting_id]);

  useEffect(() => { const t = setInterval(() => send({ type: "ping" }), 10000); return () => clearInterval(t); }, [send]);
  useEffect(() => { const held = peers.current; return () => { wanted.current = false; ws.current?.close(); held.forEach((p) => p.pc.close()); held.clear(); }; }, []);

  const join = useCallback(() => { wanted.current = true; tries.current = 0; setPhase("connecting"); connect.current(); }, []);
  return { phase, reason, me, people, streams, join, leave: () => finish("idle"), remove: (id: string) => send({ type: "remove", to: id }), end: () => send({ type: "end" }) };
}
