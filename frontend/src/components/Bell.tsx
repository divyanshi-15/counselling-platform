import { useEffect, useRef, useState } from "react";
import { Bell as BellIcon } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { cn } from "@/lib/utils";

type List = components["schemas"]["NotificationsOut"];

/** What is waiting for this person. Entries name the kind of thing only, so nothing private shows on a shared screen. */
export function Bell() {
  const t = useT();
  const { pathname } = useLocation();
  const [list, setList] = useState<List | null>(null);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    const load = () => { if (!document.hidden) api<List>("/notifications").then((d) => live && setList(d)).catch(() => undefined); };
    load();
    const timer = setInterval(load, 60_000);
    return () => { live = false; clearInterval(timer); };
  }, [pathname]);
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", away);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", away); };
  }, [open]);
  const unread = list?.unread ?? 0;
  function toggle() {
    setOpen((o) => !o);
    if (!open && unread) api<List>("/notifications/read", { method: "POST" }).then((d) => setList({ ...d, items: list!.items })).catch(() => undefined);
  }
  return (
    <div ref={box} className="relative">
      <Button variant="ghost" className="relative px-2" aria-expanded={open} aria-label={unread ? `${t("bell")} (${unread})` : t("bell")} onClick={toggle}>
        <BellIcon className="h-5 w-5" />
        {unread > 0 && <span className="absolute right-0 top-0 min-w-5 rounded-full bg-destructive px-1 text-xs font-medium text-white">{unread > 9 ? "9+" : unread}</span>}
      </Button>
      {open && (
        <div className="fixed inset-x-4 top-16 z-50 max-h-96 overflow-y-auto rounded-xl border bg-background p-2 text-sm shadow-lg sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:w-80">
          {!list?.items.length ? <p className="p-3 text-muted-foreground">{t("bellNone")}</p> : (
            <ul>{list.items.map((n) => (
              <li key={n.id}><Link to={n.link} onClick={() => setOpen(false)} className={cn("block rounded-lg p-3 hover:bg-primary-soft", !n.read && "font-medium")}>
                {t(`n_${n.kind}` as Key)}<span className="block text-xs font-normal text-muted-foreground">{new Date(n.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span></Link></li>
            ))}</ul>
          )}
        </div>
      )}
    </div>
  );
}
