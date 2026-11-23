/**
 * The "Cairn Lite" switch (layout/lite.ts). The same control sits in the sidebar footer, in the
 * account menu and in Account settings, in both modes: a switch must not move or vanish when you
 * click it. On = Cairn Lite (simple), off = Full Cairn (every part).
 */
import clsx from "clsx";
import { useLite } from "./lite";

export const LITE_HINT = "Cairn Lite shows the main parts only. Turn it off to see every part of Cairn.";

/** The track and knob only (no text). Decorative when `decorative` (inside a labelled button). */
export function SwitchTrack({ on, decorative = false, className }: { on: boolean; decorative?: boolean; className?: string }) {
  return (
    <span
      aria-hidden={decorative || undefined}
      className={clsx(
        "relative inline-flex h-4 w-7 shrink-0 items-center rounded-full border transition-colors",
        on ? "border-accent bg-accent" : "border-line-strong bg-subtle",
        className,
      )}
    >
      <span className={clsx("absolute h-3 w-3 rounded-full shadow-xs transition-transform", on ? "translate-x-3 bg-surface" : "translate-x-0.5 bg-muted")} />
    </span>
  );
}

/**
 * A labelled switch button (role="switch"). `compact`: the track only, for the icon rail (the
 * label stays as aria-label and as a tooltip).
 */
export function LiteSwitch({ compact = false, className, onChanged }: { compact?: boolean; className?: string; onChanged?: (lite: boolean) => void }) {
  const [lite, setLite] = useLite();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={lite}
      aria-label={compact ? "Cairn Lite" : undefined}
      title={LITE_HINT}
      onClick={() => {
        setLite(!lite);
        onChanged?.(!lite);
      }}
      className={clsx(
        "inline-flex items-center gap-2 rounded-md text-xs text-muted transition-colors hover:bg-subtle hover:text-fg",
        compact ? "h-9 w-9 justify-center" : "h-9 px-2",
        className,
      )}
    >
      {!compact && <span className="whitespace-nowrap">Cairn Lite</span>}
      <SwitchTrack on={lite} decorative />
    </button>
  );
}
