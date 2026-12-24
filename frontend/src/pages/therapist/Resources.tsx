import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmButton } from "@/components/ConfirmButton";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/PageHeader";
import { ResourceList, TOPICS } from "@/components/Resources";
import { RichEditor } from "@/components/RichText";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { useFetch } from "@/lib/useFetch";
import { Shell, type Schemas } from "./common";

type Item = Schemas["ResourceOut"];

function Editor({ start, onDone }: { start: Item | null; onDone: () => void }) {
  const t = useT();
  const [f, setF] = useState({ title: start?.title ?? "", summary: start?.summary ?? "", body: start?.body ?? "", url: start?.url ?? "", language: start?.language ?? "en", topic: start?.topic ?? "general", public: start?.public ?? false });
  const [link, setLink] = useState(!!start?.url);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try { await api(`/therapists/me/resources${start ? `/${start.id}` : ""}`, { method: start ? "PUT" : "POST", json: { ...f, body: link ? null : f.body, url: link ? f.url : null } }); onDone(); } catch (err) { setError(err); setBusy(false); }
  }
  const select = "h-10 rounded-md border bg-background px-3";
  return (
    <Card><CardHeader><CardTitle>{start ? "Change resource" : "New resource"}</CardTitle></CardHeader><CardContent><form className="space-y-3 text-sm" onSubmit={(e) => void save(e)}>
      <div className="space-y-1"><Label htmlFor="rs-title">Title</Label><Input id="rs-title" required minLength={3} maxLength={120} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></div>
      <div className="space-y-1"><Label htmlFor="rs-summary">One-line summary</Label><Input id="rs-summary" required minLength={3} maxLength={300} value={f.summary} onChange={(e) => setF({ ...f, summary: e.target.value })} /></div>
      <div className="flex flex-wrap gap-4"><label className="flex items-center gap-2">Topic <select className={select} value={f.topic} onChange={(e) => setF({ ...f, topic: e.target.value })}>{TOPICS.map((x) => <option key={x} value={x}>{t(`tp_${x}` as Key)}</option>)}</select></label>
        <label className="flex items-center gap-2">Language <select className={select} value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })}><option value="en">English</option><option value="hi">Hindi</option></select></label></div>
      <fieldset className="flex gap-4"><legend className="sr-only">Kind</legend><label className="flex items-center gap-2"><input type="radio" name="kind" checked={!link} onChange={() => setLink(false)} />Article</label><label className="flex items-center gap-2"><input type="radio" name="kind" checked={link} onChange={() => setLink(true)} />Link to another site</label></fieldset>
      {link ? <div className="space-y-1"><Label htmlFor="rs-url">Address</Label><Input id="rs-url" type="url" required pattern="https://.*" placeholder="https://" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} /></div>
        : <RichEditor id="rs-body" label="Article" value={f.body} onChange={(v) => setF({ ...f, body: v })} />}
      <label className="flex items-center gap-2"><input type="checkbox" checked={f.public} onChange={(e) => setF({ ...f, public: e.target.checked })} />Show on our public page. Otherwise only clients you share it with can read it.</label>
      {error != null && <ErrorMsg error={error} />}<div className="flex gap-2"><Button disabled={busy}>Save</Button><Button type="button" variant="ghost" onClick={onDone}>Close</Button></div></form></CardContent></Card>
  );
}

function Body() {
  const { data, error, reload } = useFetch<Schemas["ResourcesOut"]>("/therapists/me/resources");
  const [editing, setEditing] = useState<Item | "new" | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  const edit = (r: Item) => api<Item>(`/resources/${r.id}`).then(setEditing).catch(setFailed);
  return (
    <div className="space-y-4"><PageHeader title="Resources" /><p className="text-sm text-muted-foreground">Articles and links for your clients. Share one from a client's page.</p>
      {editing ? <Editor key={editing === "new" ? "new" : editing.id} start={editing === "new" ? null : editing} onDone={() => { setEditing(null); reload(); }} /> : <Button variant="outline" onClick={() => setEditing("new")}>Add a resource</Button>}
      {failed != null && <ErrorMsg error={failed} />}
      {data.items.length === 0 ? <Empty>Nothing here yet.</Empty> : <ResourceList items={data.items}>{(r) => <div className="flex flex-wrap items-center gap-2"><Badge>{r.public ? "public" : "only when shared"}</Badge>
        {r.mine && <><Button variant="ghost" onClick={() => void edit(r)}>Change</Button><ConfirmButton label="Delete" question="Delete this? Clients you shared it with lose it too." yes="Yes, delete" no="Keep it" onConfirm={() => api(`/therapists/me/resources/${r.id}`, { method: "DELETE" }).then(reload)} /></>}</div>}</ResourceList>}
    </div>
  );
}
export default function Resources() { return <Shell><Body /></Shell>; }

/** On a client's page: what was shared with them, and a picker to share more. */
export function ClientResources({ clientId }: { clientId: string }) {
  const lib = useFetch<Schemas["ResourcesOut"]>("/therapists/me/resources");
  const shared = useFetch<Schemas["SharedListOut"]>(`/clients/${clientId}/resources`);
  const [pick, setPick] = useState("");
  const [error, setError] = useState<unknown>(null);
  if (!lib.data || !shared.data) return shared.error != null ? <ErrorMsg error={shared.error} /> : <Loading />;
  const done = new Set(shared.data.items.map((s) => s.resource_id));
  const left = lib.data.items.filter((r) => !done.has(r.id));
  return (
    <div className="space-y-3 text-sm">
      {shared.data.items.length === 0 ? <p className="text-muted-foreground">Nothing shared yet.</p> : <ul className="divide-y">{shared.data.items.map((s) => <li key={s.resource_id} className="flex justify-between gap-2 py-2"><span>{s.title}</span><span className="text-muted-foreground">{s.opened_at ? "opened" : "not opened yet"}</span></li>)}</ul>}
      {left.length > 0 && <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); setError(null); void api(`/clients/${clientId}/resources/${pick}`, { method: "POST" }).then(() => { setPick(""); shared.reload(); }).catch(setError); }}>
        <select aria-label="Resource to share" required className="h-10 max-w-full rounded-md border bg-background px-3" value={pick} onChange={(e) => setPick(e.target.value)}><option value="">Choose a resource</option>{left.map((r) => <option key={r.id} value={r.id}>{r.title}</option>)}</select><Button>Share</Button></form>}
      {error != null && <ErrorMsg error={error} />}
    </div>
  );
}
