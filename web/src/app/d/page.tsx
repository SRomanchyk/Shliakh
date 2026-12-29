import type { Metadata } from "next";
import DriverLauncher from "@/views/DriverLauncher";

export const metadata: Metadata = { title: "Шлях · водій" };

// Стартова сторінка водія з головного екрана й зі сповіщень: відкриває особисте посилання, збережене на телефоні.
export default function Page() {
  return <DriverLauncher />;
}
