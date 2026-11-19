/**
 * Reactions in the Log (PLAN B1): hidden by default ("Include reactions" turns them on), and
 * grouped per item when shown: "Tom and 2 others reacted to Bias is 2 K".
 * Used by the Log "By day" page (TimelinePage) and "Live" (ActivityPage).
 */
import type { ActorRef } from "@/api/core";

export function isReactionKind(kind: string | undefined | null): boolean {
  return !!kind && kind.startsWith("reaction.");
}

type Groupable = {
  kind: string;
  actor: ActorRef;
  summary: string;
  entityKey: string;
  entityTitle: string;
};

const nameOf = (a: ActorRef) => (a.agent ? `agent:${a.agent.id}` : a.user ? `user:${a.user.id}` : "?");

/**
 * Keep the order of `items`; drop "reaction.removed"; merge every "reaction.added" on the same
 * item into its first (newest) row, whose summary becomes "and N others reacted to <title>".
 * `view` maps an item to the fields above; `withSummary` returns a copy with a new summary.
 */
export function groupReactions<T>(items: T[], view: (it: T) => Groupable, withSummary: (it: T, summary: string) => T): T[] {
  // rows in order; a reaction group is a placeholder (its key) filled in at the end
  const rows: ({ item: T } | { group: string })[] = [];
  const groups = new Map<string, { first: T; who: Set<string>; title: string }>();
  for (const it of items) {
    const v = view(it);
    if (!isReactionKind(v.kind)) {
      rows.push({ item: it });
      continue;
    }
    if (v.kind !== "reaction.added") continue;
    const g = groups.get(v.entityKey);
    if (g) {
      g.who.add(nameOf(v.actor));
      continue;
    }
    groups.set(v.entityKey, { first: it, who: new Set([nameOf(v.actor)]), title: v.entityTitle });
    rows.push({ group: v.entityKey });
  }
  return rows.map((r) => {
    if ("item" in r) return r.item;
    const g = groups.get(r.group)!;
    const others = g.who.size - 1;
    const what = g.title ? `reacted to ${g.title}` : "reacted";
    return withSummary(g.first, others > 0 ? `and ${others} ${others === 1 ? "other" : "others"} ${what}` : what);
  });
}
