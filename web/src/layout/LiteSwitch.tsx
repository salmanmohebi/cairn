/**
 * The "Cairn Lite" switch (layout/lite.ts), in the sidebar footer only (also in the icon rail).
 * On = Cairn Lite (8 rows), off = Full Cairn (12 rows). Pages look the same in both modes.
 */
import clsx from "clsx";
import { useLite } from "./lite";

const LITE_HINT = "Cairn Lite shows the 8 main parts. Turn it off to also see Literature, Submissions, Log and Code.";

/** The track and knob only (no text). Decorative when `decorative` (inside a labelled button). */
function SwitchTrack({ on, decorative = false, className }: { on: boolean; decorative?: boolean; className?: string }) {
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
 * A labelled switch button (role="switch"). `compact`: the icon rail shows the word "Lite" or
 * "Full" (the name stays "Cairn Lite", and the tooltip explains it).
 */
export function LiteSwitch({ compact = false, className, onChanged }: { compact?: boolean; className?: string; onChanged?: (lite: boolean) => void }) {
  const [lite, setLite] = useLite();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={lite}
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
      {compact ? (
        <>
          {/* the rail: a short visible word for the mode (the name stays "Cairn Lite") */}
          <span className="sr-only">Cairn Lite</span>
          <span aria-hidden className="text-meta font-medium">
            {lite ? "Lite" : "Full"}
          </span>
        </>
      ) : (
        <>
          <span className="whitespace-nowrap">Cairn Lite</span>
          <SwitchTrack on={lite} decorative />
        </>
      )}
    </button>
  );
}
