export default function Logo({ light = false, size = 22 }: { light?: boolean; size?: number }) {
  const stroke = light ? "#ffffff" : "#00777d";
  return (
    <span className="flex items-center gap-2">
      <svg width={size} height={size} viewBox="0 0 36 36" aria-hidden="true">
        <circle cx="18" cy="18" r="15" fill="none" stroke={stroke} strokeWidth="3.5" />
        <path d="M11 19l5 5 10-12" fill="none" stroke={stroke} strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className={`text-[15px] font-bold tracking-tight ${light ? "text-white" : "text-plum"}`}>Шлях</span>
    </span>
  );
}
