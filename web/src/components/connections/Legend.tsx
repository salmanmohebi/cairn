import { BadgeCheck, CircleDashed } from "lucide-react";
import { useState } from "react";
import type { Family } from "@/api/connections";
import { FAMILY_LABEL, FAMILY_VAR } from "./family";

const FAMILIES: Family[] = ["data", "work", "claim", "think", "problem", "source"];

function Line({ color, dash, width = 1.6, arrow }: { color: string; dash?: string; width?: number; arrow?: boolean }) {
  return (
    <svg width="28" height="10" viewBox="0 0 28 10" aria-hidden className="shrink-0">
      <line x1="1" y1="5" x2={arrow ? 21 : 27} y2="5" style={{ stroke: color, strokeWidth: width, strokeDasharray: dash }} />
      {arrow && <polygon points="21,1 27,5 21,9" style={{ fill: color }} />}
    </svg>
  );
}

/** "How to read this": what the colours, lines and rings mean. Closed by default (one quiet button). */
export function Legend() {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-meta text-muted">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="rounded-control px-1 hover:text-fg focus-visible:outline-2 focus-visible:outline-accent">
        {open ? "Hide how to read this" : "How to read this"}
      </button>
      {open && (
        <div className="mt-1.5 grid gap-x-4 gap-y-1.5 sm:grid-cols-3">
          <ul className="space-y-1">
            {FAMILIES.map((f) => (
              <li key={f} className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: FAMILY_VAR[f] }} aria-hidden />
                {FAMILY_LABEL[f]}
              </li>
            ))}
          </ul>
          <ul className="space-y-1">
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-lineage)" arrow /> used by, produced (arrows point from what came first)
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-supports)" arrow /> + supports
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-opposes)" arrow /> − contradicts
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-informs)" arrow /> ~ informs
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-problem)" dash="2 4" /> affects, fixes
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-loose)" width={1} /> related, mentioned in, basis for
            </li>
            <li className="flex items-center gap-1.5">
              <Line color="var(--g-lineage)" dash="6 4" /> made by an agent, not confirmed
            </li>
          </ul>
          <ul className="space-y-1">
            <li className="flex items-center gap-1.5">
              <span className="inline-flex h-3 w-5 shrink-0 items-center justify-center rounded-sm border-2 border-fg/60" aria-hidden />
              <BadgeCheck size={12} className="shrink-0 text-ok" aria-hidden /> checked
            </li>
            <li className="flex items-center gap-1.5">
              <span className="h-3 w-5 shrink-0 rounded-sm border border-fg/60" aria-hidden />
              <CircleDashed size={12} className="shrink-0" aria-hidden /> not checked
            </li>
            <li className="flex items-center gap-1.5">
              <span className="h-3 w-5 shrink-0 rounded-sm border-2" style={{ borderColor: "var(--g-suspect)" }} aria-hidden /> ! needs a new check (a problem in what it rests on, or it changed after its check)
            </li>
            <li className="flex items-center gap-1.5">
              <span className="w-5 shrink-0 text-center line-through" aria-hidden>
                ab
              </span>{" "}
              retracted, failed, deprecated (the word says which)
            </li>
            <li>Click a box to centre on it. Cmd/Ctrl-click opens it.</li>
          </ul>
        </div>
      )}
    </div>
  );
}
