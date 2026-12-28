import PublicShell from "@/components/public/PublicShell";

/** Публічні сторінки без входу (П-2, П-3): спільна шапка й підвал. Головна (П-1) — у app/page.tsx. */
export default function PublicLayout({ children }: { children: React.ReactNode }) {
  return <PublicShell>{children}</PublicShell>;
}
