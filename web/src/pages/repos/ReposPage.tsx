import { Archive, CircleDot, FolderGit2, GitCommitHorizontal, GitPullRequest, Lock, Plus, Star, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRepos, type Repo } from "@/api/github";
import { Badge, Button, EmptyState, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { ConnectRepoModal, SyncButton, SyncedAt } from "./shared";

/** Repos (module K): the GitHub repositories connected to this project. */
export default function ReposPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const { data, isLoading, error } = useRepos(slug);
  const [connecting, setConnecting] = useState(false);
  const repos = data ?? [];

  return (
    <div>
      <PageHeader
        title="Repos"
        description="GitHub repositories of this project: their issues, pull requests, commits and README, next to the work in Cairn."
        actions={
          canWrite &&
          repos.length > 0 && (
            <Button variant="primary" icon={<Plus size={15} aria-hidden />} onClick={() => setConnecting(true)}>
              Connect a repo
            </Button>
          )
        }
      />
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : repos.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 />}
          title="No repos connected yet"
          action={
            canWrite && (
              <Button variant="primary" icon={<Plus size={15} aria-hidden />} onClick={() => setConnecting(true)}>
                Connect a repo
              </Button>
            )
          }
        >
          Connect the GitHub repos of the project. You can then see their issues and commits here, create GitHub issues from Cairn and import GitHub issues.
        </EmptyState>
      ) : (
        <ul className="grid gap-4 md:grid-cols-2">
          {repos.map((r) => (
            <RepoCard key={r.id} slug={slug} repo={r} canWrite={canWrite} />
          ))}
        </ul>
      )}
      {canWrite && <ConnectRepoModal slug={slug} open={connecting} onClose={() => setConnecting(false)} />}
    </div>
  );
}

function RepoCard({ slug, repo, canWrite }: { slug: string; repo: Repo; canWrite: boolean }) {
  const why = repo.why.replace(/[#*_`>[\]]/g, "").trim();
  return (
    <li className="flex min-w-0 flex-col rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong">
      <div className="flex items-start gap-2">
        <FolderGit2 size={18} className="mt-0.5 shrink-0 text-muted" aria-hidden />
        <div className="min-w-0 flex-1">
          <Link to={repo.cairn_url} className="block truncate font-semibold text-fg hover:text-accent">
            <span className="font-normal text-muted">{repo.owner}/</span>
            {repo.name}
          </Link>
          {repo.description && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{repo.description}</p>}
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-1">
          {repo.private && (
            <Badge icon={<Lock size={11} aria-hidden />} title="Private on GitHub">
              private
            </Badge>
          )}
          {repo.archived && (
            <Badge tone="warn" icon={<Archive size={11} aria-hidden />}>
              archived
            </Badge>
          )}
        </div>
      </div>
      {why && <p className="mt-3 line-clamp-3 text-sm text-fg">{why}</p>}
      {repo.hidden ? (
        <p className="mt-3 text-sm text-muted">This repo is private on GitHub. Only project members can see its issues and commits.</p>
      ) : (
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted">
          <Link to={`${repo.cairn_url}`} className="inline-flex items-center gap-1 hover:text-fg" title="Open issues">
            <CircleDot size={14} className="text-ok" aria-hidden /> {repo.counts.open_issues} open
          </Link>
          <Link to={`${repo.cairn_url}?tab=prs`} className="inline-flex items-center gap-1 hover:text-fg" title="Open pull requests">
            <GitPullRequest size={14} aria-hidden /> {repo.counts.open_prs} PRs
          </Link>
          <Link to={`${repo.cairn_url}?tab=commits`} className="inline-flex items-center gap-1 hover:text-fg" title="Recent commits">
            <GitCommitHorizontal size={14} aria-hidden /> {repo.counts.commits} commits
          </Link>
          {repo.stars > 0 && (
            <span className="inline-flex items-center gap-1" title="Stars">
              <Star size={13} aria-hidden /> {repo.stars}
            </span>
          )}
        </div>
      )}
      <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3 [&:not(:first-child)]:mt-4">
        <div className="flex min-w-0 items-center gap-2">
          {repo.last_error ? (
            <span className="inline-flex min-w-0 items-center gap-1 text-xs text-warn" title={repo.last_error}>
              <TriangleAlert size={13} className="shrink-0" aria-hidden />
              <span className="truncate">Sync problem</span>
            </span>
          ) : (
            <SyncedAt repo={repo} />
          )}
        </div>
        {canWrite && <SyncButton slug={slug} repo={repo} size="sm" />}
      </div>
    </li>
  );
}
