import { api } from "./api";

export const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

export async function currentPush(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  return (await (await navigator.serviceWorker.getRegistration("/"))?.pushManager.getSubscription()) ?? null;
}

/** Ask the browser, then tell the server where to send. Returns false when the person said no. */
export async function startPush(key: string, lang: string): Promise<boolean> {
  if ((await Notification.requestPermission()) !== "granted") return false;
  const reg = await navigator.serviceWorker.register(`/sw.js?lang=${lang}`, { scope: "/" });
  await navigator.serviceWorker.ready;
  const bytes = Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes });
  await api("/account/push", { method: "POST", json: { endpoint: sub.endpoint } });
  return true;
}

/** Before logging out, so the next person at this browser is not told about someone else's account. */
export async function stopPush(): Promise<void> {
  const sub = await currentPush();
  if (!sub) return;
  await api("/account/push/stop", { method: "POST", json: { endpoint: sub.endpoint } });
  await sub.unsubscribe();
}
