import type { NextConfig } from "next";

// Адреса сервера Django. Браузер звертається до /api/... на тій самій адресі, що й кабінети,
// а Next.js пересилає ці запити на Django — так працює звичайна сесія входу.
const DJANGO_URL = process.env.DJANGO_URL ?? "http://127.0.0.1:8000";

// Заголовки безпеки для сторінок кабінетів (аудит безпеки, docs/security-audit.md). Відповіді /api/... сюди не
// входять: їх уже захищає Django, а CSP на PDF-файлах заважала б вбудованому переглядачу браузера.
// CSP — перелік, звідки сторінці можна брати скрипти, стилі й картинки:
//   - unpkg.com — бібліотека карти Leaflet (src/lib/leaflet.ts, з перевіркою цілісності SRI);
//   - tile.openstreetmap.org — плитки карти;
//   - 'unsafe-inline' для скриптів потрібен самому Next.js (дані сторінки вбудовуються в HTML); прибрати
//     можна лише з nonce у proxy.ts, а це вимикає статичну попередню збірку сторінок.
// У режимі розробки (next dev) додатково дозволено eval і WebSocket — для гарячого оновлення.
const DEV = process.env.NODE_ENV !== "production";
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline' https://unpkg.com${DEV ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline' https://unpkg.com",
  "img-src 'self' data: blob: https://tile.openstreetmap.org https://unpkg.com",
  "font-src 'self' data:",
  `connect-src 'self'${DEV ? " ws: wss:" : ""}`,
  "worker-src 'self' blob:",
  "manifest-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const SECURITY_HEADERS = [
  { key: "Content-Security-Policy", value: CSP },
  { key: "X-Frame-Options", value: "DENY" }, // не вбудовувати кабінет у чужі сайти (клікджекінг)
  { key: "X-Content-Type-Options", value: "nosniff" },
  // Чужим сайтам іде лише адреса сайту без шляху: посилання водія /d/<код> не витікає (напр. у Google Maps),
  // а сервери плиток OpenStreetMap бачать, звідки запит (без Referer вони відповідають «403 Access blocked»)
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  // Геолокація й камера — лише самому сайту (сторінка водія); решта вимкнена
  { key: "Permissions-Policy", value: "geolocation=(self), camera=(self), microphone=(), payment=(), usb=()" },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path((?!api/).*)", headers: SECURITY_HEADERS }];
  },
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      // Django чекає скісну риску в кінці адреси; Next.js її прибирає, тож додаємо тут.
      { source: "/api/:path*", destination: `${DJANGO_URL}/api/:path*/` },
      // Публічну сторінку трекінгу (П-6) тепер віддає Next.js: src/app/t/[token]; дані — через /api/tracking/.
    ];
  },
};

export default nextConfig;
