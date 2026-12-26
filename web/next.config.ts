import type { NextConfig } from "next";

// Адреса сервера Django. Браузер звертається до /api/... на тій самій адресі, що й кабінети,
// а Next.js пересилає ці запити на Django — так працює звичайна сесія входу.
const DJANGO_URL = process.env.DJANGO_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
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
      // Публічна сторінка трекінгу для складу (П-6).
      { source: "/t/:path*", destination: `${DJANGO_URL}/t/:path*/` },
    ];
  },
};

export default nextConfig;
