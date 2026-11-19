/**
 * Reactions bar for any entity (module J owns this file; keep the props contract).
 * Props: { projectSlug, targetType, targetId }. API: GET/POST /api/projects/{slug}/reactions.
 * Optional `initial` (counts from a list response, e.g. the feed) avoids one request per card.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Check, CircleQuestionMark, Lightbulb, PartyPopper, Plus, ThumbsUp, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "@/api/client";
import { qk, REACTION_KINDS, useMe, useProject, type ReactionCount, type ReactionKind, type Reactions as ReactionsData } from "@/api/core";
import { actorName } from "./ActorBadge";

export type ReactionsProps = {
  projectSlug: string;
  targetType: string;
  targetId: string;
  className?: string;
  /** counts already loaded by a list (skips the first request) */
  initial?: ReactionCount[];
  /** smaller chips, for cards */
  compact?: boolean;
};

export const REACTION_META: Record<ReactionKind, { icon: LucideIcon; label: string; tone: string }> = {
  like: { icon: ThumbsUp, label: "Like", tone: "text-info" },
  idea: { icon: Lightbulb, label: "Good idea", tone: "text-warn" },
  question: { icon: CircleQuestionMark, label: "Question", tone: "text-violet" },
  agree: { icon: Check, label: "Agree", tone: "text-ok" },
  disagree: { icon: X, label: "Disagree", tone: "text-danger" },
  celebrate: { icon: PartyPopper, label: "Celebrate", tone: "text-accent" },
};

function whoText(c: ReactionCount): string {
  const names = c.actors.map((a) => actorName(a));
  const shown = names.slice(0, 6).join(", ");
  const more = names.length > 6 ? ` and ${names.length - 6} more` : "";
  return `${REACTION_META[c.kind]?.label ?? c.kind}: ${shown}${more}`;
}

export function Reactions({ projectSlug, targetType, targetId, className, initial, compact }: ReactionsProps) {
  const qc = useQueryClient();
  const key = qk.reactions(projectSlug, targetType, targetId);
  const { data: me } = useMe();
  const { data: project } = useProject(projectSlug);
  const canReact = !!me?.user && !!project?.my_role && (me.scopes ?? []).includes("write");
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pickerRef = useRef<HTMLDivElement>(null);

  const { data } = useQuery({
    queryKey: key,
    queryFn: () => api.get<ReactionsData>(`/projects/${projectSlug}/reactions`, { target_type: targetType, target_id: targetId }),
    enabled: !!projectSlug && !!targetType && !!targetId,
    initialData: initial ? { target_type: targetType, target_id: targetId, counts: initial } : undefined,
    staleTime: initial ? 30_000 : 0,
  });

  const toggle = useMutation({
    mutationFn: (kind: ReactionKind) => api.post<ReactionsData>(`/projects/${projectSlug}/reactions`, { target_type: targetType, target_id: targetId, kind }),
    onMutate: async (kind) => {
      setError(null);
      await qc.cancelQueries({ queryKey: key });
      const prev = qc.getQueryData<ReactionsData>(key);
      if (prev) {
        const counts = [...prev.counts];
        const i = counts.findIndex((c) => c.kind === kind);
        if (i >= 0) {
          const c = counts[i];
          const next = { ...c, mine: !c.mine, count: c.count + (c.mine ? -1 : 1) };
          if (next.count <= 0) counts.splice(i, 1);
          else counts[i] = next;
        } else {
          counts.push({ kind, count: 1, mine: true, actors: [] });
        }
        qc.setQueryData(key, { ...prev, counts });
      }
      return { prev };
    },
    onError: (err, _kind, ctx) => {
      if (ctx?.prev) qc.setQueryData(key, ctx.prev);
      setError(errorMessage(err));
    },
    onSuccess: (fresh) => qc.setQueryData(key, fresh),
  });

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !pickerRef.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const counts = (data?.counts ?? []).filter((c) => c.count > 0);
  if (!canReact && counts.length === 0) return null;
  const order = (k: string) => REACTION_KINDS.indexOf(k as ReactionKind);
  counts.sort((a, b) => order(a.kind) - order(b.kind));

  const chip = compact ? "h-6 px-1.5 text-xs gap-1" : "h-7 px-2 text-xs gap-1.5";
  return (
    <div className={clsx("flex flex-wrap items-center gap-1.5", className)} role="group" aria-label="Reactions">
      {counts.map((c) => {
        const meta = REACTION_META[c.kind];
        const Icon = meta?.icon ?? ThumbsUp;
        return (
          <button
            key={c.kind}
            type="button"
            disabled={!canReact || toggle.isPending}
            onClick={() => toggle.mutate(c.kind)}
            title={c.actors.length ? whoText(c) : meta?.label}
            aria-pressed={c.mine}
            aria-label={`${meta?.label ?? c.kind}: ${c.count}`}
            className={clsx(
              "inline-flex items-center rounded-full border font-medium transition-colors disabled:cursor-default",
              chip,
              c.mine ? "border-accent/40 bg-accent-soft text-fg" : "border-line bg-surface text-muted enabled:hover:bg-subtle enabled:hover:text-fg",
            )}
          >
            <Icon size={compact ? 12 : 13} className={meta?.tone} aria-hidden />
            <span className="tabular-nums">{c.count}</span>
          </button>
        );
      })}
      {canReact && (
        <div ref={pickerRef} className="relative">
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-haspopup="menu"
            aria-expanded={open}
            aria-label="Add a reaction"
            title="Add a reaction"
            className={clsx("inline-flex items-center rounded-full border border-dashed border-line text-muted hover:border-line-strong hover:text-fg", chip)}
          >
            <Plus size={compact ? 12 : 13} aria-hidden />
            {!compact && counts.length === 0 && <span>React</span>}
          </button>
          {open && (
            <div role="menu" className="absolute bottom-full left-0 z-40 mb-1.5 flex gap-0.5 rounded-full border border-line bg-surface p-1 shadow-lg">
              {REACTION_KINDS.map((k) => {
                const meta = REACTION_META[k];
                const mine = data?.counts.find((c) => c.kind === k)?.mine;
                return (
                  <button
                    key={k}
                    type="button"
                    role="menuitem"
                    title={meta.label}
                    aria-label={meta.label}
                    onClick={() => {
                      setOpen(false);
                      toggle.mutate(k);
                    }}
                    className={clsx("rounded-full p-1.5 hover:bg-subtle", mine && "bg-accent-soft")}
                  >
                    <meta.icon size={16} className={meta.tone} aria-hidden />
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
      {error && <span className="text-xs text-danger">{error}</span>}
    </div>
  );
}
