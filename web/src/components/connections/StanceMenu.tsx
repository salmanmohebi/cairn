import clsx from "clsx";
import { Check } from "lucide-react";
import { useConfirmLink, useSetStance, type Stance } from "@/api/connections";
import { errorMessage } from "@/api/client";
import { Menu, type MenuItem } from "../Menu";
import { STANCE_GLYPH, STANCE_VAR, STANCE_WORD } from "./family";

export type StanceInfo = {
  stance: Stance | null;
  stance_explicit: boolean;
  /** true when an agent made the link and no person confirmed it */
  unconfirmed?: boolean;
};

/**
 * The stance of one evidence link: "+ supports" / "- contradicts" / "~ informs" (glyph + word,
 * coloured). Editors get a small menu to change it, to go back to the result's outcome, or to
 * confirm a link an agent made.
 */
export function StanceMenu({
  slug,
  linkId,
  info,
  canWrite,
  title,
  className,
  onOpenChange,
}: {
  slug: string;
  linkId?: string | null;
  info: StanceInfo;
  canWrite: boolean;
  title?: string;
  className?: string;
  onOpenChange?: (open: boolean) => void;
}) {
  const set = useSetStance(slug);
  const confirm = useConfirmLink(slug);
  const s = info.stance;
  const pill = (
    <span
      className={clsx("inline-flex items-center gap-1 whitespace-nowrap text-meta font-medium", !s && "text-muted", className)}
      style={s ? { color: STANCE_VAR[s] } : undefined}
    >
      {s ? (
        <>
          <span aria-hidden className="font-mono">
            {STANCE_GLYPH[s]}
          </span>
          {STANCE_WORD[s]}
        </>
      ) : (
        "evidence"
      )}
      {s && !info.stance_explicit && <span className="sr-only"> (from the result's outcome)</span>}
    </span>
  );
  const error = set.error ?? confirm.error;
  if (!canWrite || !linkId)
    return (
      <span title={title} className="inline-flex">
        {pill}
      </span>
    );
  const choose = (stance: Stance | null) => set.mutate({ id: linkId, stance });
  const items: MenuItem[] = [
    { heading: "This evidence…" },
    ...(["supports", "opposes", "informs"] as Stance[]).map((st) => ({
      label: (
        <span className="inline-flex items-center gap-2">
          <span className="w-3 font-mono" style={{ color: STANCE_VAR[st] }} aria-hidden>
            {STANCE_GLYPH[st]}
          </span>
          {STANCE_WORD[st].charAt(0).toUpperCase() + STANCE_WORD[st].slice(1)}
          {info.stance_explicit && s === st && (
            <>
              <Check size={13} className="text-muted" aria-hidden />
              <span className="sr-only">(current)</span>
            </>
          )}
        </span>
      ),
      onClick: () => choose(st),
    })),
    ...(info.stance_explicit ? [{ divider: true as const }, { label: "Use the result's outcome", onClick: () => choose(null) }] : []),
    ...(info.unconfirmed ? [{ divider: true as const }, { label: "Confirm this link", onClick: () => linkId && confirm.mutate({ id: linkId }) }] : []),
  ];
  return (
    <span className="inline-flex items-center gap-1" title={error ? errorMessage(error) : title}>
      <Menu
        label={`Stance: ${s ? STANCE_WORD[s] : "not set"}. Change`}
        align="left"
        buttonClassName="nodrag nopan rounded-control px-1 hover:bg-subtle focus-visible:outline-2 focus-visible:outline-accent"
        trigger={pill}
        items={items}
        onOpenChange={onOpenChange}
      />
      {error && <span className="text-meta text-danger">Not saved</span>}
    </span>
  );
}
