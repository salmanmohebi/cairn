import clsx from "clsx";
import { Archive, BookOpen, ChevronDown, CircleDot, ExternalLink, FolderGit2, GitCommitHorizontal, GitPullRequest, Lock, MessageSquare, Search, Settings2, Tag } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { ENTITY_LABELS, useCanWrite, useMe, useProjectSlug, type EntityType } from "@/api/core";
import {
  useDisconnectRepo,
  useGhCommits,
  useGhItem,
  useGhItems,
  useGitHubToken,
  useImportGhItem,
  useRepo,
  useUpdateRepo,
  type GhItem,
  type GhItemKind,
  type LinkedEntity,
  type Repo,
} from "@/api/github";
import { ApiError } from "@/api/client";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Markdown, Menu, Modal, PageHeader, PageSpinner, Select, Spinner, Tabs, Textarea, TimeAgo, formatDate, useTabParam, type TabItem } from "@/components";
import { GhStateBadge, ghStateInfo } from "@/components/slots/GitHubChips";
import { SyncButton, SyncError, SyncedAt } from "./shared";

const ICON_COLOR = { ok: "text-ok", violet: "text-violet", danger: "text-danger" } as Record<string, string>;

/** Repo page (module K): issues, pull requests, commits, README and settings of a connected repo. */
export default function RepoPage() {
  const slug = useProjectSlug();
  const { owner = "", name = "" } = useParams();
  const key = `${owner}/${name}`;
  const canWrite = useCanWrite(slug);
  const { data: repo, isLoading, error } = useRepo(slug, key);
  const [tab, setTab] = useTabParam("issues");
  const [params, setParams] = useSearchParams();
  const itemNumber = Number(params.get("item")) || null;
  const openItem = (n: number | null) => {
    const next = new URLSearchParams(params);
    if (n) next.set("item", String(n));
    else next.delete("item");
    setParams(next, { replace: !n });
  };

  if (isLoading) return <PageSpinner />;
  if (error || !repo) {
    const notFound = error instanceof ApiError && error.status === 404;
    return (
      <div>
        <PageHeader breadcrumbs={[{ label: "Code", to: `/p/${slug}/repos` }, { label: key }]} title={key} />
        {notFound ? (
          <EmptyState icon={<FolderGit2 />} title="This repo is not connected" action={<Link to={`/p/${slug}/repos`} className="text-sm text-accent hover:underline">See the connected repos</Link>}>
            It may have been disconnected, or the link is wrong.
          </EmptyState>
        ) : (
          <ErrorBox error={error} />
        )}
      </div>
    );
  }

  const tabs: TabItem[] = [
    { id: "issues", label: "Issues", count: repo.hidden ? undefined : repo.counts.open_issues, icon: <CircleDot size={14} aria-hidden /> },
    { id: "prs", label: "Pull requests", count: repo.hidden ? undefined : repo.counts.open_prs, icon: <GitPullRequest size={14} aria-hidden /> },
    { id: "commits", label: "Commits", count: repo.hidden ? undefined : repo.counts.commits, icon: <GitCommitHorizontal size={14} aria-hidden /> },
    { id: "readme", label: "README", icon: <BookOpen size={14} aria-hidden /> },
    ...(canWrite ? [{ id: "settings", label: "Settings", icon: <Settings2 size={14} aria-hidden /> }] : []),
  ];
  const active = tabs.some((t) => t.id === tab) ? tab : "issues";

  return (
    <div>
      <PageHeader
        breadcrumbs={[{ label: "Code", to: `/p/${slug}/repos` }, { label: key }]}
        title={
          <span className="break-all">
            <span className="font-normal text-muted">{repo.owner}/</span>
            {repo.name}
          </span>
        }
        badges={
          <>
            {repo.private && <Badge icon={<Lock size={11} aria-hidden />}>private</Badge>}
            {repo.archived && <Badge tone="warn" icon={<Archive size={11} aria-hidden />}>archived</Badge>}
            <Badge>branch {repo.default_branch}</Badge>
            <SyncedAt repo={repo} />
          </>
        }
        description={repo.description || undefined}
        actions={
          <>
            <a href={repo.url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex h-9 items-center gap-1.5 rounded-md px-3 text-sm font-medium text-muted hover:bg-subtle hover:text-fg">
              GitHub <ExternalLink size={14} aria-hidden />
            </a>
            {canWrite && <SyncButton slug={slug} repo={repo} />}
          </>
        }
      />
      <SyncError repo={repo} className="mb-4" />
      {repo.why.trim() && (
        <div className="mb-6 rounded-lg border border-line bg-surface px-4 py-3">
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Why it matters</p>
          <Markdown projectSlug={slug} compact>
            {repo.why}
          </Markdown>
        </div>
      )}
      <Tabs tabs={tabs} value={active} onChange={setTab} className="mb-4" />
      {repo.hidden && active !== "settings" ? (
        <EmptyState icon={<Lock />} title="Private on GitHub">
          This repo is private on GitHub. Only project members can see its issues, commits and README.
        </EmptyState>
      ) : active === "issues" || active === "prs" ? (
        <ItemsTab key={active} slug={slug} repo={repo} kind={active === "prs" ? "pr" : "issue"} canWrite={canWrite} onOpen={openItem} />
      ) : active === "commits" ? (
        <CommitsTab slug={slug} repo={repo} />
      ) : active === "readme" ? (
        <ReadmeTab repo={repo} />
      ) : (
        <SettingsTab slug={slug} repo={repo} />
      )}
      {itemNumber && !repo.hidden && <ItemModal slug={slug} repo={repo} number={itemNumber} canWrite={canWrite} onClose={() => openItem(null)} />}
    </div>
  );
}

// ---------------------------------------------------------------- issues and PRs

function TrackedChips({ items }: { items: LinkedEntity[] }) {
  if (items.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {items.map((e) => (
        <Link key={`${e.type}:${e.id}`} to={e.url} onClick={(ev) => ev.stopPropagation()} className="inline-flex max-w-56 items-center gap-1 rounded-full bg-accent-soft px-2 py-0.5 text-xs font-medium text-accent hover:underline" title={`Tracked in Cairn: ${e.title}`}>
          <span className="shrink-0">{ENTITY_LABELS[e.type as EntityType] ?? e.type}</span>
          <span className="truncate">{e.title}</span>
        </Link>
      ))}
    </span>
  );
}

function ImportMenu({ slug, repo, item, size = "sm" }: { slug: string; repo: Repo; item: GhItem; size?: "sm" | "md" }) {
  const imp = useImportGhItem(slug, repo.key);
  const navigate = useNavigate();
  const run = (as: "issue" | "task") => imp.mutate({ number: item.number, as }, { onSuccess: (r) => navigate(r.entity.url) });
  if (item.kind !== "issue" || item.tracked_by.length > 0) return null;
  return (
    <span className="inline-flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
      {imp.error && <span className="text-xs text-danger">{imp.error instanceof Error ? imp.error.message : "Import failed"}</span>}
      <Menu
        label="Import into Cairn"
        trigger={
          <span className={clsx("inline-flex items-center gap-1 rounded-md border border-line bg-surface font-medium text-fg shadow-xs hover:bg-subtle", size === "sm" ? "h-7 px-2 text-xs" : "h-9 px-3 text-sm")}>
            {imp.isPending ? <Spinner size={12} /> : null}
            Import <ChevronDown size={12} aria-hidden />
          </span>
        }
        items={[
          { label: "As a Cairn issue", onClick: () => run("issue") },
          { label: "As a Cairn task", onClick: () => run("task") },
        ]}
      />
    </span>
  );
}

function ItemsTab({ slug, repo, kind, canWrite, onOpen }: { slug: string; repo: Repo; kind: GhItemKind; canWrite: boolean; onOpen: (n: number) => void }) {
  const [state, setState] = useState("open");
  const [q, setQ] = useState("");
  const [label, setLabel] = useState("");
  const { data, isLoading, error, isFetching } = useGhItems(slug, repo.key, { kind, state, q: q.trim() || undefined, label: label || undefined });
  const items = data?.items ?? [];
  const what = kind === "pr" ? "pull requests" : "issues";
  const states = kind === "pr" ? ["open", "merged", "closed", "all"] : ["open", "closed", "all"];
  const filtered = state !== "open" || !!q.trim() || !!label;

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative w-full sm:w-64">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
          <Input aria-label={`Search ${what}`} placeholder="Search or #number…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" />
        </div>
        <div className="w-40">
          <Select aria-label="State" value={state} onChange={(e) => setState(e.target.value)} options={states.map((s) => ({ value: s, label: s === "all" ? "All" : s[0].toUpperCase() + s.slice(1) }))} />
        </div>
        {label && (
          <button type="button" onClick={() => setLabel("")} className="inline-flex items-center gap-1 rounded-full bg-subtle px-2 py-0.5 text-xs text-fg hover:bg-line" title="Clear the label filter">
            <Tag size={11} aria-hidden /> {label} ×
          </button>
        )}
        {isFetching && !isLoading && <Spinner size={14} />}
        {data && <span className="ml-auto text-xs text-muted">{data.total === items.length ? `${data.total} ${what}` : `${items.length} of ${data.total}`}</span>}
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <EmptyState icon={kind === "pr" ? <GitPullRequest /> : <CircleDot />} title={filtered ? `No ${what} match` : `No open ${what}`}>
          {repo.last_synced_at ? (filtered ? "Try another filter." : `GitHub has no open ${what} in this repo.`) : "This repo was not synced yet. Press Sync now."}
        </EmptyState>
      ) : (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {items.map((it) => {
            const st = ghStateInfo(it.state, it.kind);
            return (
              <li key={it.id}>
                {/* the title is the one button that opens the item; it covers the row (after:inset-0),
                    and the label and Import buttons sit above it, so no control is inside another */}
                <div className="relative flex gap-3 px-4 py-3 focus-within:bg-subtle hover:bg-subtle">
                  <st.Icon size={16} className={clsx("mt-0.5 shrink-0", ICON_COLOR[st.tone])} aria-label={st.label} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-start gap-x-2 gap-y-1">
                      <button
                        type="button"
                        onClick={() => onOpen(it.number)}
                        className="min-w-0 text-left font-medium text-fg after:absolute after:inset-0 after:content-[''] focus-visible:outline-none"
                      >
                        {it.title}
                      </button>
                      {it.labels.map((l) => (
                        <button
                          key={l}
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setLabel(l);
                          }}
                          className="relative z-10 rounded-full border border-line px-1.5 text-[11px] text-muted hover:border-line-strong hover:text-fg"
                        >
                          {l}
                        </button>
                      ))}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                      <span className="font-mono">#{it.number}</span>
                      {it.author && <span>by {it.author}</span>}
                      {it.updated_at && (
                        <span>
                          updated <TimeAgo date={it.updated_at} />
                        </span>
                      )}
                      {it.comments > 0 && (
                        <span className="inline-flex items-center gap-0.5">
                          <MessageSquare size={11} aria-hidden /> {it.comments}
                        </span>
                      )}
                      <span className="relative z-10">
                        <TrackedChips items={it.tracked_by} />
                      </span>
                    </div>
                  </div>
                  {canWrite && (
                    <div className="relative z-10">
                      <ImportMenu slug={slug} repo={repo} item={it} />
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function ItemModal({ slug, repo, number, canWrite, onClose }: { slug: string; repo: Repo; number: number; canWrite: boolean; onClose: () => void }) {
  const { data: item, isLoading, error } = useGhItem(slug, repo.key, number);
  return (
    <Modal open onClose={onClose} size="lg" title={item ? <span className="break-words">{item.title}</span> : `${repo.key}#${number}`}>
      {isLoading ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : error || !item ? (
        <ErrorBox error={error ?? "Not found"} />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
            <GhStateBadge state={item.state} kind={item.kind} />
            <span className="font-mono">{item.key}</span>
            {item.author && <span>opened by {item.author}</span>}
            {item.created_at && <span>on {formatDate(item.created_at)}</span>}
          </div>
          {(item.labels.length > 0 || item.assignees.length > 0) && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
              {item.labels.map((l) => (
                <Badge key={l} icon={<Tag size={10} aria-hidden />}>
                  {l}
                </Badge>
              ))}
              {item.assignees.length > 0 && <span>assigned to {item.assignees.join(", ")}</span>}
            </div>
          )}
          <div className="rounded-md border border-line px-4 py-3">{item.body?.trim() ? <Markdown>{item.body}</Markdown> : <p className="text-sm text-muted">No description.</p>}</div>
          {item.tracked_by.length > 0 && (
            <div className="text-sm">
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Tracked in Cairn by</p>
              <TrackedChips items={item.tracked_by} />
            </div>
          )}
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
            {item.comments > 0 && <span className="mr-auto text-xs text-muted">{item.comments} comments on GitHub</span>}
            {canWrite && <ImportMenu slug={slug} repo={repo} item={item} size="md" />}
            <a href={item.url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line bg-surface px-3.5 text-sm font-medium text-fg shadow-xs hover:bg-subtle">
              Open on GitHub <ExternalLink size={14} aria-hidden />
            </a>
          </div>
        </div>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------- commits

function CommitsTab({ slug, repo }: { slug: string; repo: Repo }) {
  const { data, isLoading, error } = useGhCommits(slug, repo.key);
  if (error) return <ErrorBox error={error} />;
  if (isLoading) return <PageSpinner />;
  const commits = data ?? [];
  if (commits.length === 0)
    return (
      <EmptyState icon={<GitCommitHorizontal />} title="No commits yet">
        {repo.last_synced_at ? `No commits on ${repo.default_branch}.` : "This repo was not synced yet. Press Sync now."}
      </EmptyState>
    );
  const logged = commits.filter((c) => c.steps.length > 0).length;
  return (
    <div>
      <p className="mb-3 text-sm text-muted">
        Last {commits.length} commits on <span className="font-mono">{repo.default_branch}</span>. {logged > 0 ? `${logged} of them are logged as steps in Cairn.` : "Steps with a matching git commit show a “logged as step” chip."}
      </p>
      <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
        {commits.map((c) => (
          <li key={c.sha} className="flex gap-3 px-4 py-3">
            <GitCommitHorizontal size={16} className="mt-0.5 shrink-0 text-muted" aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="break-words text-sm font-medium text-fg" title={c.message}>
                {c.title}
              </p>
              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                {c.author && <span>{c.author}</span>}
                {c.date && <TimeAgo date={c.date} />}
                {c.steps.map((s) => (
                  <Link key={s.id} to={s.url} className="inline-flex max-w-64 items-center gap-1 rounded-full bg-ok-soft px-2 py-0.5 font-medium text-ok hover:underline" title={`Step: ${s.title}`}>
                    logged as step <span className="truncate font-normal">· {s.title}</span>
                  </Link>
                ))}
              </div>
            </div>
            <a href={c.url} target="_blank" rel="noopener noreferrer nofollow" className="shrink-0 self-start rounded border border-line px-1.5 py-0.5 font-mono text-xs text-muted hover:text-fg" title="Open on GitHub">
              {c.short_sha}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- README

function ReadmeTab({ repo }: { repo: Repo }) {
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_16rem]">
      <div className="min-w-0 rounded-lg border border-line bg-surface px-4 py-4 sm:px-6">
        {repo.readme?.trim() ? (
          <Markdown>{repo.readme}</Markdown>
        ) : (
          <p className="text-sm text-muted">{repo.last_synced_at ? "This repo has no README." : "This repo was not synced yet."}</p>
        )}
      </div>
      <aside className="min-w-0">
        <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted">
          <Tag size={13} aria-hidden /> Releases
        </h3>
        {repo.releases.length === 0 ? (
          <p className="text-sm text-muted">No releases.</p>
        ) : (
          <ul className="space-y-2">
            {repo.releases.map((r) => (
              <li key={r.tag || r.url} className="text-sm">
                <a href={r.url} target="_blank" rel="noopener noreferrer nofollow" className="font-medium text-fg hover:text-accent hover:underline">
                  {r.name || r.tag}
                </a>
                <div className="flex flex-wrap gap-x-2 text-xs text-muted">
                  <span className="font-mono">{r.tag}</span>
                  {r.published_at && <span>{formatDate(r.published_at)}</span>}
                  {r.prerelease && <span>pre-release</span>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </aside>
    </div>
  );
}

// ---------------------------------------------------------------- settings

function SettingsTab({ slug, repo }: { slug: string; repo: Repo }) {
  const update = useUpdateRepo(slug, repo.key);
  const disconnect = useDisconnectRepo(slug, repo.key);
  const { data: me } = useMe();
  const token = useGitHubToken();
  const navigate = useNavigate();
  const [why, setWhy] = useState(repo.why);
  const [branch, setBranch] = useState(repo.default_branch);
  const [autoImport, setAutoImport] = useState(!!repo.auto_import_label);
  const [label, setLabel] = useState(repo.auto_import_label || "cairn");
  const [saved, setSaved] = useState(false);
  const [confirm, setConfirm] = useState(false);
  useEffect(() => {
    setWhy(repo.why);
    setBranch(repo.default_branch);
    setAutoImport(!!repo.auto_import_label);
    setLabel(repo.auto_import_label || "cairn");
  }, [repo.why, repo.default_branch, repo.auto_import_label]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    update.mutate(
      { why, default_branch: branch.trim() || repo.default_branch, auto_import_label: autoImport ? label.trim() : "" },
      {
        onSuccess: () => {
          setSaved(true);
          setTimeout(() => setSaved(false), 2500);
        },
      },
    );
  };
  const mine = !!me?.user && repo.connected_by?.id === me.user.id;
  const hasToken = !!token.data?.connected;

  return (
    <div className="max-w-2xl space-y-6">
      <Card title="Repo settings">
        <form onSubmit={submit} className="space-y-4">
          <Textarea label="Why it matters" rows={5} value={why} onChange={(e) => setWhy(e.target.value)} hint="Markdown. Saved in the project folder (repos/)." />
          <Input label="Branch for commits" value={branch} maxLength={200} onChange={(e) => setBranch(e.target.value)} hint="Cairn shows the last 100 commits of this branch." />
          <div className="space-y-2">
            <label className="flex items-start gap-2 text-sm text-fg">
              <input type="checkbox" className="mt-0.5 accent-[var(--color-accent)]" checked={autoImport} onChange={(e) => setAutoImport(e.target.checked)} />
              <span>
                Import GitHub issues with this label as Cairn issues
                <span className="block text-xs text-muted">On every sync, each open GitHub issue with the label becomes a Cairn issue (only once).</span>
              </span>
            </label>
            {autoImport && <Input aria-label="Label" value={label} maxLength={50} onChange={(e) => setLabel(e.target.value)} className="max-w-48" />}
          </div>
          <ErrorBox error={update.error} />
          <div className="flex items-center justify-end gap-3">
            {saved && <span className="text-sm text-ok">Saved.</span>}
            <Button type="submit" variant="primary" loading={update.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Card>
      <Card title="Token for reads">
        <p className="text-sm text-fg">
          {repo.connected_by ? (
            repo.reads_with_token ? (
              <>
                Cairn reads this repo with the GitHub token of <strong>{mine ? "you" : repo.connected_by.name}</strong>.
              </>
            ) : (
              <>
                Cairn reads this repo without a token ({mine ? "you have" : `${repo.connected_by.name} has`} no GitHub token). Only public repos work this way, with a lower rate limit.
              </>
            )
          ) : (
            "Cairn reads this repo without a token. Only public repos work this way."
          )}
        </p>
        {!mine && hasToken && (
          <div className="mt-3 flex justify-end">
            <Button loading={update.isPending} onClick={() => update.mutate({ use_my_token: true })}>
              Use my token
            </Button>
          </div>
        )}
        {!hasToken && token.data && (
          <p className="mt-2 text-xs text-muted">
            Add your token in{" "}
            <Link to="/settings" className="text-accent hover:underline">
              Account settings
            </Link>{" "}
            to use it here.
          </p>
        )}
      </Card>
      <Card title="Disconnect">
        <p className="mb-3 text-sm text-muted">Removes the repo and its cached issues and commits from this project. Nothing changes on GitHub. Cairn issues and tasks that track GitHub issues keep their links.</p>
        <ErrorBox error={disconnect.error} className="mb-3" />
        {confirm ? (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="mr-auto text-sm text-fg">Disconnect {repo.key}?</span>
            <Button onClick={() => setConfirm(false)}>Cancel</Button>
            <Button variant="danger" loading={disconnect.isPending} onClick={() => disconnect.mutate(undefined, { onSuccess: () => navigate(`/p/${slug}/repos`) })}>
              Disconnect
            </Button>
          </div>
        ) : (
          <div className="flex justify-end">
            <Button variant="danger" onClick={() => setConfirm(true)}>
              Disconnect repo
            </Button>
          </div>
        )}
      </Card>
    </div>
  );
}
