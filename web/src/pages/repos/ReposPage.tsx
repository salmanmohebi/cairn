import { TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRepos, type Repo } from "@/api/github";
import { ErrorBox, PageHeader, PageSpinner } from "@/components";
import { LiteEmpty, LiteLink, LiteList, LiteRow, plainText } from "@/layout/LiteParts";
import { FullNote } from "@/pages/guide/FullNote";
import { SyncedAt } from "./shared";

/** Code (a Full Cairn row): the GitHub repos of this project. Editors connect a repo in
 * Project settings › GitHub (in Lite and Full); this page lists them. */
export default function ReposPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const { data, isLoading, error } = useRepos(slug);
  const repos = data ?? [];
  const canConnect = canWrite;
  const settings = `/p/${slug}/settings#github`;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Code"
        description="GitHub repos of this project: their issues, pull requests, commits and README, next to the work in Cairn."
        actions={canConnect && repos.length > 0 && <LiteLink to={settings}>Connect a repo in Settings</LiteLink>}
      />
      <FullNote />
      {isLoading && <PageSpinner />}
      <ErrorBox error={error} />
      {data && repos.length === 0 && (
        <LiteEmpty>
          No repos connected yet.{" "}
          {canConnect ? (
            <>
              Connect one in{" "}
              <Link to={settings} className="text-accent hover:underline">
                Settings › GitHub
              </Link>
              . Then you see its issues and commits here, and you can create GitHub issues from Cairn.
            </>
          ) : (
            "An editor of the project can connect one in Settings › GitHub."
          )}
        </LiteEmpty>
      )}
      {repos.length > 0 && (
        <LiteList>
          {repos.map((r) => (
            <RepoRow key={r.id} repo={r} />
          ))}
        </LiteList>
      )}
    </div>
  );
}

function RepoRow({ repo }: { repo: Repo }) {
  const sub = repo.description || plainText(repo.why);
  return (
    <LiteRow
      to={repo.cairn_url}
      title={
        <>
          <span className="font-normal text-muted">{repo.owner}/</span>
          {repo.name}
        </>
      }
      sub={sub || undefined}
      dim={repo.archived}
      meta={
        repo.hidden ? (
          <span>Private on GitHub. Only project members see its issues and commits.</span>
        ) : (
          <>
            <span>{repo.counts.open_issues} open issues</span>
            <span aria-hidden>·</span>
            <span>{repo.counts.open_prs} pull requests</span>
            <span aria-hidden>·</span>
            <span>{repo.counts.commits} commits</span>
            {repo.private && (
              <>
                <span aria-hidden>·</span>
                <span>private</span>
              </>
            )}
            {repo.archived && (
              <>
                <span aria-hidden>·</span>
                <span>archived</span>
              </>
            )}
          </>
        )
      }
      right={
        repo.last_error ? (
          <span className="inline-flex items-center gap-1 text-meta text-warn" title={repo.last_error}>
            <TriangleAlert size={13} aria-hidden /> Sync problem
          </span>
        ) : (
          <SyncedAt repo={repo} className="text-meta whitespace-nowrap text-muted" />
        )
      }
    />
  );
}
