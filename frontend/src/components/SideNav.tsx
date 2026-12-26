import { useState } from "react";
import { BadgeCheck, BookOpen, Building2, CalendarClock, CalendarDays, ClipboardCheck, ClipboardList, CreditCard, FolderHeart, Globe, Home, Inbox, LineChart, Mail, Menu, MessageCircle, NotebookPen, Route as RouteIcon, SmilePlus, Star, UserRound, UsersRound, X, BellRing, History, type LucideIcon } from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";
import { useT, type Key } from "@/lib/i18n";
import { cn } from "@/lib/utils";

type Item = [to: string, label: string, icon: LucideIcon];
type Section = [heading: string, items: Item[]];

function useSections(role: string | undefined): Section[] {
  const t = useT();
  const k = (key: Key) => t(key);
  if (role === "client") return [
    ["", [["/client", k("navHome"), Home], ["/client/sessions", k("sesTitle"), CalendarDays], ["/client/messages", k("msgTitle"), MessageCircle], ["/client/check-in", k("checkin"), SmilePlus]]],
    [k("navPractise"), [["/client/journal", k("journal"), NotebookPen], ["/client/journeys", k("journeys"), RouteIcon], ["/client/insights", k("insights"), LineChart], ["/client/screening", k("scrTitle"), ClipboardList], ["/client/resources", k("rsTitle"), BookOpen], ["/client/groups", k("grTitle"), UsersRound]]],
    [k("navYours"), [["/client/invoices", k("payTitle"), CreditCard], ["/client/care-record", k("crTitle"), FolderHeart], ["/client/reminders", k("reminders"), BellRing]]],
  ];
  if (role === "therapist") return [
    ["", [["/therapist", "Today", Home], ["/therapist/clients", "Clients", FolderHeart], ["/therapist/bookings", "Bookings", CalendarDays], ["/therapist/messages", "Messages", MessageCircle], ["/therapist/inbox", "Approval inbox", Inbox]]],
    ["Your practice", [["/therapist/availability", "Availability", CalendarClock], ["/therapist/intake-form", "Intake form", ClipboardList], ["/therapist/groups", "Groups", UsersRound], ["/therapist/resources", "Resources", BookOpen], ["/therapist/payments", "Payments", CreditCard]]],
    ["You", [["/therapist/profile", "Profile and verification", UserRound], ["/therapist/activity", "Agent activity", History]]],
  ];
  if (role === "practice_owner") return [["", [["/owner", "Overview", Home], ["/owner/payments", "Payments", CreditCard], ["/owner/companies", "Companies", Building2], ["/owner/enquiries", "Enquiries", Mail], ["/owner/web-address", "Web address", Globe], ["/owner/plan", "Plan", BadgeCheck]]]];
  if (role === "front_desk") return [["", [["/desk", "Today", Home], ["/desk/book", "Book", CalendarDays], ["/desk/payments", "Payments", CreditCard]]]];
  if (role === "admin") return [["", [["/admin", "Verification", ClipboardCheck], ["/admin/reviews", "Reviews", Star], ["/admin/contact-messages", "Contact messages", Mail], ["/admin/plans", "Plan payments", CreditCard], ["/admin/activity", "Activity log", History]]]];
  return [];
}

const HOMES = ["/client", "/desk", "/therapist", "/owner", "/admin"];

/** The signed-in person's own pages, always in reach: a column beside the page, or a bar at the bottom of a phone. */
export function useOwnPages(role: string | undefined): Section[] {
  const { pathname } = useLocation();
  const sections = useSections(role);
  const root = sections[0]?.[1][0][0];
  const inCall = /\/(session|group-session)\//.test(pathname);
  return root && !inCall && (pathname === root || pathname.startsWith(`${root}/`) || pathname === "/account") ? sections : [];
}

export function SideNav({ sections, label }: { sections: Section[]; label: string }) {
  return (
    <nav aria-label={label} className="print:hidden sticky top-16 hidden max-h-[calc(100vh-4rem)] w-56 shrink-0 space-y-5 self-start overflow-y-auto py-6 pr-2 lg:block">
      {sections.map(([heading, items], i) => <div key={i} className="space-y-1">
        {heading && <p className="px-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{heading}</p>}
        {items.map(([to, text, Icon]) => (
          <NavLink key={to} to={to} end={HOMES.includes(to)} className={({ isActive }) => cn("flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition-colors", isActive ? "bg-primary-soft font-medium text-primary-hover" : "text-muted-foreground hover:bg-muted hover:text-foreground")}>
            <Icon className="h-4 w-4 shrink-0" aria-hidden />{text}</NavLink>))}
      </div>)}
    </nav>
  );
}

export function BottomNav({ sections, label }: { sections: Section[]; label: string }) {
  const t = useT();
  const { pathname } = useLocation();
  const [openAt, setOpenAt] = useState("");
  const open = openAt === pathname;  // following a link closes the list
  const all = sections.flatMap(([, items]) => items);
  const bar = all.slice(0, all.length > 5 ? 4 : 5);
  const cell = "flex min-w-0 flex-1 flex-col items-center gap-0.5 px-1 py-2 text-[11px] leading-tight";
  return (
    <nav aria-label={label} className="print:hidden sticky bottom-0 z-30 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden">
      {open && <div id="all-pages" className="grid max-h-[60vh] grid-cols-2 gap-1 overflow-y-auto border-b p-3 sm:grid-cols-3">{all.slice(bar.length).map(([to, text, Icon]) => (
        <NavLink key={to} to={to} className={({ isActive }) => cn("flex items-center gap-2 rounded-xl px-3 py-3 text-sm", isActive ? "bg-primary-soft font-medium" : "hover:bg-muted")}><Icon className="h-4 w-4 shrink-0 text-primary" aria-hidden />{text}</NavLink>))}</div>}
      <div className="flex">
        {bar.map(([to, text, Icon]) => <NavLink key={to} to={to} end={HOMES.includes(to)} className={({ isActive }) => cn(cell, isActive ? "font-medium text-primary-hover" : "text-muted-foreground")}><Icon className="h-5 w-5" aria-hidden /><span className="max-w-full truncate">{text}</span></NavLink>)}
        {all.length > bar.length && <button type="button" className={cn(cell, "text-muted-foreground")} aria-expanded={open} aria-controls="all-pages" onClick={() => setOpenAt(open ? "" : pathname)}>{open ? <X className="h-5 w-5" aria-hidden /> : <Menu className="h-5 w-5" aria-hidden />}{t("navMore")}</button>}
      </div>
    </nav>
  );
}
