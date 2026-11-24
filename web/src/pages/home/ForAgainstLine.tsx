/**
 * The one-line "For and against" badge of an idea, a question or a result on list rows:
 * "3 support (2 checked) · 1 contradicts". Words, not colours (the line is the same text the
 * server builds for agents). Nothing shows when no result is linked.
 */
import type { ForAgainst } from "./looseEndsApi";

export function ForAgainstLine({ fa, className }: { fa: ForAgainst | undefined; className?: string }) {
  if (!fa?.line) return null;
  return (
    <span className={className} title="Results linked as evidence: what supports it and what contradicts it">
      <span className="sr-only">For and against: </span>
      {fa.line}
    </span>
  );
}
