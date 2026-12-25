import type { components } from "@/api/schema";

export type User = components["schemas"]["UserOut"];

/** Fired when the server no longer accepts the session, so the app can ask for a new login. */
export const SIGNED_OUT = "saarthi:signed-out";

/** Fired after logging in again, so parts of the page that were refused meanwhile load themselves. */
export const SIGNED_IN = "saarthi:signed-in";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

const WORDS = {
  offline: ["We could not reach Saarthi. Check your connection and try again.", "Saarthi से संपर्क नहीं हो सका। अपना इंटरनेट जाँचें और फिर कोशिश करें।"],
  broken: ["Something went wrong on our side. What you typed is still here. Please try again in a minute.", "हमारी ओर से कुछ गड़बड़ हुई। आपका लिखा हुआ यहीं है। कृपया एक मिनट बाद फिर कोशिश करें।"],
  refused: ["This did not work. Please check what you entered and try again.", "यह नहीं हो सका। कृपया अपनी जानकारी जाँचकर फिर कोशिश करें।"],
};
const say = (k: keyof typeof WORDS) => WORDS[k][document.documentElement.lang === "hi" ? 1 : 0];

interface Problem { type?: string; loc?: (string | number)[]; msg?: string }
/** The first field the server did not accept, in words. Our own rules already are a sentence. */
function check(p: Problem): string {
  if (p.type === "value_error" && p.msg) return p.msg.replace(/^Value error, /, "");
  const field = p.loc?.filter((x) => typeof x === "string" && !["body", "query", "path"].includes(x)).pop();
  return field ? `Please check "${String(field).replace(/_/g, " ")}": ${(p.msg ?? "").replace(/^./, (c) => c.toLowerCase())}.` : say("refused");
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown; params?: Record<string, string | number | undefined> } = {}): Promise<T> {
  const { json, params, headers, ...rest } = init;
  const qs = params
    ? "?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString()
    : "";
  const res = await fetch(`/api${path}${qs.length > 1 ? qs : ""}`, {
    credentials: "include",
    ...rest,
    headers: { ...(json !== undefined ? { "Content-Type": "application/json" } : {}), ...headers },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  }).catch((e) => { throw rest.signal?.aborted ? e : new ApiError(0, say("offline")); });
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event(SIGNED_OUT));
    const body: { detail?: string | Problem[] } = await res.json().catch(() => ({}));
    throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) && body.detail[0] ? check(body.detail[0]) : say(res.status >= 500 ? "broken" : "refused"));
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

type S = components["schemas"];
export type PracticePage = S["PublicPracticePage"];
export type PracticeItem = S["PublicPractice"] & { status?: string };
export type TherapistItem = S["PublicTherapist"];
