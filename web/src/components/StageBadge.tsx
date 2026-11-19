import { DotBadge, type BadgeTone } from "./Badge";

const stageTone: Record<string, BadgeTone> = {
  data: "info",
  design: "violet",
  code: "neutral",
  train: "warn",
  eval: "accent",
  write: "violet",
  submit: "ok",
  review: "warn",
  release: "ok",
  other: "neutral",
};

/** Lifecycle stage: data, design, code, train, eval, write, submit, review, release, other.
 *  Stages are neutral (B2): a neutral chip with a small colored dot, so a list of steps stays calm. */
export function StageBadge({ stage, className }: { stage: string | null | undefined; className?: string }) {
  if (!stage) return null;
  return (
    <DotBadge tone={stageTone[stage] ?? "neutral"} className={className}>
      {stage}
    </DotBadge>
  );
}
