import OverviewView from "@/views/OverviewView";

// Кабінет показується лише після входу, тож перевірку «миттєвої навігації» тут вимкнено.
export const instant = false;

export default function Page() {
  return <OverviewView />;
}
