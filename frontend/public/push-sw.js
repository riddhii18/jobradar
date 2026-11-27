// Web push handlers, imported into the generated service worker (vite.config.ts:
// workbox.importScripts). The server sends JSON: {title, body, url, tag}.

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "JobRadar", {
      body: data.body || "New matches",
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      tag: data.tag || "jobradar", // a newer push replaces the older one
      data: { url: data.url || "/" },
    }),
  );
});

// Tapping the notification opens the app on the right screen (or focuses it if open).
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const path = (event.notification.data && event.notification.data.url) || "/";
  const target = new URL(path, self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      for (const w of windows) {
        if (w.url.startsWith(self.location.origin) && "focus" in w) {
          w.navigate(target);
          return w.focus();
        }
      }
      return self.clients.openWindow(target);
    }),
  );
});
