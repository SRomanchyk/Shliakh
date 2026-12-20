export default function Logo({ dark = true, subtitle = true }: { dark?: boolean; subtitle?: boolean }) {
  return (
    <span className="flex items-center gap-3">
      <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
        <circle cx="18" cy="18" r="15" fill="none" stroke={dark ? "#2dd4bf" : "#0f766e"} strokeWidth="3" />
        <path d="M11 19l5 5 10-12" fill="none" stroke={dark ? "#2dd4bf" : "#0f766e"} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span>
        <span className={`block text-xl font-extrabold tracking-tight ${dark ? "text-white" : "text-neutral-900"}`}>Шлях</span>
        {subtitle && (
          <span className={`block text-xs ${dark ? "text-neutral-400" : "text-neutral-600"}`}>гарантовані перевезення</span>
        )}
      </span>
    </span>
  );
}
