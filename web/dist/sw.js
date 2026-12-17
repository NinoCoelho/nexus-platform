// Service worker do Nexus — só entrega Web Push (sem cache; não é PWA).
// Payload (core/push/sender.py): { title, body, session_id, request_id, kind }
self.addEventListener("install", (e) => e.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  if (!event.data) return;
  let p;
  try { p = event.data.json(); } catch { p = { title: "Nexus", body: event.data.text() }; }
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      // Com uma aba visível o aviso já aparece dentro do app.
      if (wins.some((c) => c.visibilityState === "visible")) return;
      await self.registration.showNotification(p.title || "Nexus", {
        body: p.body || "",
        tag: p.request_id || "nexus",
        data: { session_id: p.session_id || "" },
      });
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const c of wins) {
        if (new URL(c.url).origin === self.location.origin) return c.focus();
      }
      return self.clients.openWindow("/");
    })(),
  );
});
