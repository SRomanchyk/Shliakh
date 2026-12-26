import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Шлях — гарантовані вантажоперевезення",
  description: "Платформа прямих вантажоперевезень: замовник, перевізник, відправник і одержувач без посередників",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="uk" className="h-full antialiased">
      <body className="min-h-full">{children}</body>
    </html>
  );
}
