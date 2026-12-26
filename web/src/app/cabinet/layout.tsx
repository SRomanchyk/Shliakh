import TopBar from "@/components/TopBar";
import { SessionProvider } from "@/lib/session";

export default function CabinetLayout({ children }: LayoutProps<"/cabinet">) {
  return (
    <SessionProvider>
      <TopBar />
      <main>{children}</main>
    </SessionProvider>
  );
}
