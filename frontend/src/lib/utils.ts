import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));

/** ₹ with Indian digit grouping, e.g. ₹12,34,567 */
export const inr = (n: number) => `₹${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(n)}`;
export const pct = (n: number | null | undefined) => (n == null ? "–" : `${Math.round(n * 100)}%`);
/** A day. "2026-12-31" is that day everywhere, not midnight in London, which is the evening before in America. */
export const dayText = (iso: string, lang?: string) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString(lang === "hi" ? "hi-IN" : [], { dateStyle: "medium" });

const HERE = Intl.DateTimeFormat().resolvedOptions().timeZone;
/** Set only for somebody outside India: which clock the times on the page follow. */
export const abroad = /^Asia\/(Kolkata|Calcutta)$/.test(HERE) ? "" : HERE.replace(/_/g, " ");
const zone = (d: Date) => abroad && new Intl.DateTimeFormat([], { timeZoneName: "short" }).formatToParts(d).find((p) => p.type === "timeZoneName")?.value;
export function timeText(iso: string, lang?: string) {
  const d = new Date(iso), z = zone(d);
  return d.toLocaleString(lang === "hi" ? "hi-IN" : [], { dateStyle: "medium", timeStyle: "short" }) + (z ? ` ${z}` : "");
}

/** "Jan 2027", or "Jan 2027 to Mar 2027" when months are counted together. */
export const monthRange = (first: string, last: string) => [...new Set([first, last])].map((m) => new Date(`${m}-01T00:00:00Z`).toLocaleString("en-IN", { month: "short", year: "numeric", timeZone: "UTC" })).join(" to ");
export const monthLabel = (ym: string) => new Date(`${ym}-01T00:00:00Z`).toLocaleString("en-IN", { month: "short", timeZone: "UTC" });
