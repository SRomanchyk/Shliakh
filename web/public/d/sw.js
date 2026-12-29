/* Service worker сторінки водія (/d/…). Область дії — лише сторінки водія (scope /d/).
 * Показує push-сповіщення від платформи «Шлях» і по натиску відкриває сторінку водія.
 * Офлайн-роботу сторінки забезпечує src/lib/driverOffline.ts — тут кешування немає. */

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

function safeUrl(url) {
  return typeof url === "string" && url.startsWith("/d/") && !url.slice(1).includes("//") ? url : "/d/";
}

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { body: event.data ? event.data.text() : "" };
  }
  const title = data.title || "Шлях · водій";
  const options = {
    body: data.body || "Нове сповіщення",
    tag: data.tag || "shliakh",
    renotify: true,
    icon: "/d/icon-192.png",
    badge: "/d/icon-192.png",
    data: { url: safeUrl(data.url), id: data.id },
    requireInteraction: Boolean(data.sound),
    silent: false,
    vibrate: data.sound ? [400, 200, 400, 200, 400] : [200],
  };
  event.waitUntil(
    (async () => {
      await self.registration.showNotification(title, options);
      // Відкрита сторінка водія одразу підтягує нове сповіщення (банер і звук)
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const w of windows) w.postMessage({ type: "shliakh-push", id: data.id, sound: Boolean(data.sound) });
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = safeUrl(event.notification.data && event.notification.data.url);
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      // Уже відкрита сторінка водія — перейти до неї (особисте посилання вже в адресі)
      for (const w of windows) {
        if (new URL(w.url).pathname.startsWith("/d/")) {
          await w.focus();
          w.postMessage({ type: "shliakh-push-open", url });
          return;
        }
      }
      await self.clients.openWindow(url);
    })(),
  );
});
