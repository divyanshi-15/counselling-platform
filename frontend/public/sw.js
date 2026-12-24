/* Shows a fixed sentence when something is waiting, and opens Saarthi when it is tapped. A push carries no content, so nothing
   private can appear on a locked screen. This worker does not cache pages. */
const HI = new URL(self.location.href).searchParams.get("lang") === "hi";
self.addEventListener("push", (event) => {
  event.waitUntil(self.registration.showNotification("Saarthi", {
    body: HI ? "आपके लिए कुछ नया है। देखने के लिए टैप करें।" : "Something is waiting for you. Tap to open.",
    icon: "/apple-touch-icon.png", badge: "/favicon-32.png", tag: "saarthi", renotify: true,
  }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((open) => (open[0] ? open[0].focus() : self.clients.openWindow("/login"))));
});
