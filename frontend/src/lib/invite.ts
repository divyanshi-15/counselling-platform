const KEY = "pending_invite_token";

/** The invitation token arrives in the URL fragment; keep it for the login/sign-up round trip, in this tab only. */
export const rememberInvite = (token: string) => sessionStorage.setItem(KEY, token);
export const pendingInvite = () => sessionStorage.getItem(KEY);
export const clearInvite = () => sessionStorage.removeItem(KEY);

/** The same for any other page opened from a link with a secret in it: out of the address bar, kept for this tab only. */
export function fragmentToken(page: string): string | null {
  const key = `token:${page}`, found = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("token");
  if (found) { sessionStorage.setItem(key, found); history.replaceState(null, "", window.location.pathname); }
  return found ?? sessionStorage.getItem(key);
}
