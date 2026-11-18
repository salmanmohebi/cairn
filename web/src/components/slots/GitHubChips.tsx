import clsx from "clsx";
import { CircleCheck, CircleDot, ExternalLink, FolderGit2, GitCommitHorizontal, GitMerge, GitPullRequest, GitPullRequestClosed } from "lucide-react";
import { Link } from "react-router";
import { parseItemKey, useGhItemByKey, useTracked } from "@/api/github";
import { Badge, type BadgeTone } from "../Badge";
import type { EntitySlotProps } from "./types";

type StateInfo = { tone: BadgeTone; label: string; Icon: typeof CircleDot };

/** Colors and icons like GitHub: open green, merged and done purple, closed PR red. */
export function ghStateInfo(state: string, kind: string): StateInfo {
  if (state === "merged") return { tone: "violet", label: "merged", Icon: GitMerge };
  if (kind === "pr") return state === "open" ? { tone: "ok", label: "open", Icon: GitPullRequest } : { tone: "danger", label: "closed", Icon: GitPullRequestClosed };
  return state === "open" ? { tone: "ok", label: "open", Icon: CircleDot } : { tone: "violet", label: "closed", Icon: CircleCheck };
}

/** Small badge with the state of a GitHub issue or PR. */
export function GhStateBadge({ state, kind, className }: { state: string; kind: string; className?: string }) {
  if (!state) return null;
  const { tone, label, Icon } = ghStateInfo(state, kind);
  return (
    <Badge tone={tone} icon={<Icon size={12} aria-hidden />} className={className}>
      {label}
    </Badge>
  );
}

const ICON_COLOR: Record<BadgeTone, string> = {
  ok: "text-ok", violet: "text-violet", danger: "text-danger", neutral: "text-muted", accent: "text-accent", warn: "text-warn", info: "text-info",
};

/**
 * Inline chip for a GitHub issue or PR: state icon, "owner/name#12" and title, linked to the
 * repo page in Cairn. Use it for [[gh:owner/name#12]] wikilinks:
 *   <GitHubIssueChip projectSlug={slug} ghKey="owner/name#12" />
 * When the issue is not in the cache it links to GitHub instead.
 */
export function GitHubIssueChip({ projectSlug, ghKey, label, className }: { projectSlug: string; ghKey: string; label?: string; className?: string }) {
  const { data, isLoading } = useGhItemByKey(projectSlug, ghKey);
  const parts = parseItemKey(ghKey);
  const base = "inline-flex max-w-full items-baseline gap-1 rounded-md border border-line bg-subtle/60 px-1.5 py-px align-baseline text-[0.9em] no-underline";
  if (!data) {
    const href = parts ? `https://github.com/${parts.repo}/issues/${parts.number}` : undefined;
    const text = label ?? ghKey;
    return href && !isLoading ? (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow" className={clsx(base, "text-muted hover:text-fg", className)} title="Not synced yet: opens GitHub">
        <FolderGit2 size={12} className="self-center" aria-hidden />
        {text}
      </a>
    ) : (
      <span className={clsx(base, "text-muted", className)}>{text}</span>
    );
  }
  const { tone, label: stateLabel, Icon } = ghStateInfo(data.state, data.kind);
  return (
    <Link to={data.cairn_url} className={clsx(base, "text-fg hover:border-line-strong", className)} title={`${data.key} · ${stateLabel}`}>
      <Icon size={12} className={clsx("shrink-0 self-center", ICON_COLOR[tone])} aria-label={stateLabel} />
      <span className="shrink-0 font-mono text-[0.85em] text-muted">{label ?? `${data.repo.split("/")[1]}#${data.number}`}</span>
      <span className="min-w-0 truncate">{data.title}</span>
    </Link>
  );
}

/**
 * Slot (module K): side column of every entity page. GitHub issues this entity tracks, with
 * their state from the cache; on a step page, the commit the step logged.
 * Renders nothing when there is nothing to show.
 */
export function GitHubChips({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const { data } = useTracked(projectSlug, targetType, targetId);
  if (!data || (data.items.length === 0 && data.commits.length === 0)) return null;
  return (
    <section>
      <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted">
        <FolderGit2 size={13} aria-hidden /> GitHub
      </h3>
      <ul className="space-y-2">
        {data.items.map((it) => {
          const info = it.found ? ghStateInfo(it.state, it.kind) : null;
          return (
            <li key={it.link_id} className="text-sm">
              <div className="flex items-start gap-1.5">
                {info ? <info.Icon size={14} className={clsx("mt-0.5 shrink-0", ICON_COLOR[info.tone])} aria-label={info.label} /> : <CircleDot size={14} className="mt-0.5 shrink-0 text-muted" aria-hidden />}
                <div className="min-w-0 flex-1">
                  {it.found && it.cairn_url ? (
                    <Link to={it.cairn_url} className="block truncate text-fg hover:text-accent hover:underline" title={it.title}>
                      {it.title || it.key}
                    </Link>
                  ) : (
                    <span className="block truncate text-muted">{it.found ? it.title : "Not synced yet"}</span>
                  )}
                  <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                    <span className="font-mono">{it.key}</span>
                    {info && <span>{info.label}</span>}
                    {it.url && (
                      <a href={it.url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-0.5 hover:text-fg">
                        GitHub <ExternalLink size={11} aria-hidden />
                      </a>
                    )}
                  </div>
                </div>
              </div>
            </li>
          );
        })}
        {data.commits.map((c) => (
          <li key={c.sha} className="text-sm">
            <div className="flex items-start gap-1.5">
              <GitCommitHorizontal size={14} className="mt-0.5 shrink-0 text-muted" aria-hidden />
              <div className="min-w-0 flex-1">
                <a href={c.url} target="_blank" rel="noopener noreferrer nofollow" className="block truncate text-fg hover:text-accent hover:underline" title={c.title}>
                  {c.title || c.short_sha}
                </a>
                <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                  <span className="font-mono">{c.short_sha}</span>
                  <Link to={c.repo_url} className="hover:text-fg">
                    {c.repo}
                  </Link>
                </div>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
