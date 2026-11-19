import { Link } from "react-router";

export function CairnMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="7" className="fill-accent" />
      <ellipse cx="16" cy="24" rx="9" ry="3.2" fill="#ccfbf1" />
      <ellipse cx="16" cy="17.5" rx="6.5" ry="2.8" fill="#99f6e4" />
      <ellipse cx="16" cy="11.5" rx="4.3" ry="2.4" fill="#5eead4" />
      <ellipse cx="16" cy="6.8" rx="2.4" ry="1.7" fill="#2dd4bf" />
    </svg>
  );
}

export function Logo() {
  return (
    <Link to="/" aria-label="Cairn home" className="flex items-center gap-2 font-semibold tracking-tight text-fg">
      <CairnMark />
      <span className="hidden sm:inline" aria-hidden>Cairn</span>
    </Link>
  );
}
