/**
 * The small vocabulary of Connections: 6 node families (colour + icon), the stance words and
 * glyphs, and the edge words. Shared by the list, the graph, the legend and the stance menu.
 */
import {
  BookOpen,
  Bookmark,
  Bug,
  Circle,
  Database,
  FileText,
  FlaskConical,
  Footprints,
  Gavel,
  GitBranch,
  Lightbulb,
  MapPin,
  MessageCircleQuestion,
  MessageSquareWarning,
  Send,
  SquareCheck,
  Users,
  File,
  type LucideIcon,
} from "lucide-react";
import type { ConnEdge, ConnNode, Family, Stance } from "@/api/connections";
import { statusWord } from "../StatusBadge";

export const FAMILY_VAR: Record<Family, string> = {
  data: "var(--g-data)",
  work: "var(--g-work)",
  claim: "var(--g-claim)",
  think: "var(--g-think)",
  problem: "var(--g-problem)",
  source: "var(--g-source)",
  other: "var(--g-other)",
};

export const FAMILY_LABEL: Record<Family, string> = {
  data: "Data",
  work: "Work",
  claim: "Results",
  think: "Thinking",
  problem: "Problems",
  source: "Sources",
  other: "Other",
};

const TYPE_ICON: Record<string, LucideIcon> = {
  dataset: Database,
  pointer: File,
  location: MapPin,
  step: Footprints,
  run: FlaskConical,
  repo: GitBranch,
  finding: SquareCheck,
  idea: Lightbulb,
  thread: MessageCircleQuestion,
  decision: Gavel,
  issue: Bug,
  review_point: MessageSquareWarning,
  paper: BookOpen,
  doc: FileText,
  meeting: Users,
  chapter: Bookmark,
  submission: Send,
  task: SquareCheck,
};

export function typeIcon(type: string): LucideIcon {
  return TYPE_ICON[type] ?? Circle;
}

/** "+ supports" / "- contradicts" / "~ informs": a glyph and a word, never colour alone. */
export const STANCE_GLYPH: Record<Stance, string> = { supports: "+", opposes: "−", informs: "~" };
export const STANCE_WORD: Record<Stance, string> = { supports: "supports", opposes: "contradicts", informs: "informs" };
export const STANCE_VAR: Record<Stance, string> = { supports: "var(--g-supports)", opposes: "var(--g-opposes)", informs: "var(--g-informs)" };
export const STANCE_GROUP: Record<Stance, string> = { supports: "For", opposes: "Against", informs: "Informs" };

export function stanceText(s: Stance): string {
  return `${STANCE_GLYPH[s]} ${STANCE_WORD[s]}`;
}

/** "claude-code (for Lena)" */
export function agentName(e: ConnEdge): string | null {
  if (!e.agent) return null;
  return e.agent.for_person ? `${e.agent.name} (for ${e.agent.for_person})` : e.agent.name;
}

/** An agent made this link and no person has touched it yet: drawn dashed. */
export function isUnconfirmedAgent(e: ConnEdge): boolean {
  return !!e.agent && !e.confirmed;
}

/** The words of an edge: its label, the stance of an evidence link, and who made it. */
export function edgeTitle(e: ConnEdge): string {
  const parts = [e.style === "evidence" && e.stance ? stanceText(e.stance) : e.label];
  if (e.style === "evidence" && e.stance && !e.stance_explicit) parts.push("(from the result's outcome)");
  const who = agentName(e);
  if (who) parts.push(e.confirmed ? `· made by ${who}` : `· made by ${who}, not confirmed by a person yet`);
  return parts.join(" ");
}

/** The one word for an item that may be wrong because of what it rests on (or that changed after
 * its check). The same words as the trust chip. */
export const RECHECK = "Needs a new check";

/** "open data issue #1 on “Satellite snow maps”": the cause in plain words, lower-case start. */
export function causeText(n: ConnNode): string | null {
  const r = n.suspect_reason?.trim();
  if (!r) return null;
  return r.charAt(0).toLowerCase() + r.slice(1);
}

/** The word of a dead item: its own status ("failed", "retracted", "deprecated"). */
export function deadWord(n: ConnNode): string {
  return n.status ? statusWord(n.status).toLowerCase() : "no longer valid";
}

/** The words of a ring (status shown as a ring and as text, never by colour alone). */
export function ringWord(n: ConnNode): string | null {
  switch (n.ring) {
    case "checked":
      return "checked";
    case "draft":
      return "not checked";
    case "dead":
      return deadWord(n);
    case "suspect": {
      const c = causeText(n);
      return c ? `${RECHECK}: ${c}` : RECHECK;
    }
    default:
      return null;
  }
}

/** The words of an edge along its arrow (graph): arrows point from what came first to what came
 * of it, so a lineage label reads "Satellite snow maps —used by→ Training tiles". `reversed` is
 * true when the arrow points from the link's dst to its src. */
export function flowLabel(e: ConnEdge, reversed: boolean): string {
  if (e.style === "evidence" && e.stance) return stanceText(e.stance);
  if (!reversed) return e.label;
  switch (e.rel) {
    case "derived_from":
      return "used by";
    case "produced_by":
      return "produced";
    case "evidence":
      return "evidence for";
    case "relates":
      return e.label === "rests on" ? "basis for" : e.label;
    case "mentions":
      return "mentioned in";
    default:
      return e.label;
  }
}

/** The words of an edge read from the walker's side (list paths): `fromSrc` = the walker is at the
 * link's src ("rests on", "made from"), else the other way ("used by", "evidence for"). */
export function pathWord(e: ConnEdge, fromSrc: boolean): string {
  if (fromSrc || (e.style === "evidence" && e.stance)) return e.label;
  switch (e.rel) {
    case "derived_from":
      return "used by";
    case "produced_by":
      return "produced";
    case "evidence":
      return "evidence for";
    case "affects":
      return "affected by";
    case "fixes":
      return "fixed by";
    case "mentions":
      return "mentioned in";
    case "part_of":
      return "contains";
    case "tracks":
      return "tracked by";
    case "relates":
      return e.label === "rests on" ? "basis for" : e.label;
    default:
      return e.label;
  }
}

/** True for a click that should open the item instead of re-centring (Cmd or Ctrl held). */
export function wantsOpen(e: { metaKey: boolean; ctrlKey: boolean }): boolean {
  return e.metaKey || e.ctrlKey;
}
