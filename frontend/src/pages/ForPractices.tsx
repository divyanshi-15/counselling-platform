import { Building2, CalendarDays, FileSpreadsheet, Globe, HeartPulse, ShieldCheck, Video, Wallet, FolderHeart, MessageCircle, Sparkles, UsersRound } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "./client/common";
import { PlanCards } from "./owner/PlanCards";

const START = [
  ["Describe your practice", "Answer a short form. AI drafts your page and you edit it."],
  ["Get verified", "Upload one document and your therapists' registrations. Our team checks them."],
  ["Bring your clients", "Each therapist pastes their client list. Clients keep the sessions they have already paid for."],
  ["Open your hours", "Set weekly hours once. Clients book, pay and join from one place."],
] as const;

const NEW = [
  [Building2, "Counselling for companies", "Sell sessions to an employer. Staff join with a code. The company pays, sees only grouped numbers from five people up, and never learns who came."],
  [HeartPulse, "Know early when a session did not help", "Clients set the agenda before a session and answer four short questions after it. The therapist sees a drop while there is still time to talk about it."],
  [FolderHeart, "Records that belong to the client", "Clients can carry their history to a new therapist with a private link and a PIN. A therapist's own notes are never in it."],
] as const;

const DAILY = [
  [Video, "Video sessions and groups", "Rooms open in the browser. With the client's consent, an assistant drafts the notes for the therapist to check."],
  [CalendarDays, "Bookings that run themselves", "Weekly hours, time off, waiting lists, reminders and calendar files."],
  [Wallet, "Payments", "Invoices, UPI, session packages and late fees. Connect your own Razorpay account to take cards."],
  [MessageCircle, "Care between sessions", "Messages, homework, questionnaires, a mood diary and guided journeys, in English and Hindi."],
  [Sparkles, "Less preparation", "A briefing for every client on the day, with the source of each point. AI only proposes; the therapist decides."],
  [Globe, "Your name, your address", "Use your own web address. Visitors there see your practice, not other therapists."],
  [UsersRound, "One team", "Invite therapists by email. See bookings and income without seeing a single clinical note."],
  [ShieldCheck, "Safety built in", "Client writing is checked for risk without AI. A match shows Tele-MANAS 14416 at once and alerts the therapist."],
  [FileSpreadsheet, "Your data stays yours", "Clinical writing is encrypted, and clients can download what we hold about them."],
] as const;

export default function ForPractices() {
  const { data } = useFetch<Schemas["PlansOut"]>("/plans");
  return (
    <div className="space-y-14">
      <section className="space-y-4 pt-4 text-center md:pt-8">
        <h1 className="mx-auto max-w-3xl text-3xl font-semibold tracking-tight md:text-5xl">Take your counselling practice online</h1>
        <p className="mx-auto max-w-2xl text-muted-foreground md:text-lg">Your page, bookings, video, notes, payments and care between sessions in one place, whether you work alone or run a team.</p>
        <div className="flex flex-wrap justify-center gap-3"><Button asChild><Link to="/signup?role=practice">Set up my practice</Link></Button><Button asChild variant="outline"><Link to="/contact">Talk to us</Link></Button></div>
        <p className="text-sm text-muted-foreground">Joining a practice that already uses Saarthi? <Link className="underline" to="/signup?role=therapist">Join as a therapist</Link></p>
      </section>
      <section aria-labelledby="start" className="space-y-4"><h2 id="start" className="text-2xl font-semibold">How to start</h2>
        <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{START.map(([t, d], i) => <li key={t}><Card className="h-full"><CardHeader><span className="mb-1 flex h-8 w-8 items-center justify-center rounded-full bg-primary text-sm font-medium text-primary-foreground">{i + 1}</span><CardTitle className="text-base">{t}</CardTitle></CardHeader><CardContent className="text-sm text-muted-foreground">{d}</CardContent></Card></li>)}</ol></section>
      <section aria-labelledby="more" className="space-y-4"><h2 id="more" className="text-2xl font-semibold">Built around trust</h2>
        <ul className="grid gap-3 md:grid-cols-3">{NEW.map(([Icon, t, d]) => <li key={t} className="space-y-2 rounded-2xl bg-primary-soft p-5"><Icon className="h-6 w-6 text-primary" aria-hidden /><h3 className="text-lg font-semibold">{t}</h3><p className="text-sm">{d}</p></li>)}</ul></section>
      <section aria-labelledby="daily" className="space-y-4"><h2 id="daily" className="text-2xl font-semibold">Everything for the working day</h2>
        <ul className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">{DAILY.map(([Icon, t, d]) => <li key={t} className="flex gap-3"><Icon className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden /><div className="space-y-1 text-sm"><h3 className="text-base font-medium">{t}</h3><p className="text-muted-foreground">{d}</p></div></li>)}</ul></section>
      {data?.on && <section aria-labelledby="price" className="space-y-4"><h2 id="price" className="text-2xl font-semibold">Plans</h2><p className="text-muted-foreground">Try everything for {data.trial_days} days. No card needed.</p><PlanCards plans={data.plans} /></section>}
    </div>
  );
}
