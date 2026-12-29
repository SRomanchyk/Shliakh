// Маніфест сторінки водія (PWA): щоб водій додав сторінку на головний екран телефона і отримував push.
// Область дії — лише сторінки водія (/d/). start_url несе особисте посилання (?t=…): на iPhone сторінка
// з головного екрана має окреме від Safari сховище і інакше не знала б, чий це телефон.
// Сторінка /d/ спершу бере посилання, збережене на телефоні (свіжіше), і лише потім — з ?t=.

const TOKEN_RE = /^[A-Za-z0-9_-]{1,64}$/;

export function GET(request: Request) {
  const t = new URL(request.url).searchParams.get("t") ?? "";
  const start = TOKEN_RE.test(t) ? `/d/?t=${t}` : "/d/";
  const manifest = {
    name: "Шлях · водій",
    short_name: "Шлях водій",
    description: "Рейси водія: адреси, кроки рейсу, виклик на завантаження й сповіщення",
    lang: "uk",
    id: "/d/",
    start_url: start,
    scope: "/d/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#f6f4f5",
    theme_color: "#5f3f58",
    icons: [
      { src: "/d/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/d/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/d/icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
  return new Response(JSON.stringify(manifest), {
    headers: {
      "Content-Type": "application/manifest+json; charset=utf-8",
      // містить особисте посилання — не кешувати в спільних кешах
      "Cache-Control": "private, no-store",
    },
  });
}
