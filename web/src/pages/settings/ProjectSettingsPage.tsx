import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Archive, ArchiveRestore, ChevronDown, FolderGit2, Globe, HardDrive, Lock, Plus, Share2, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "@/api/client";
import { useUndoToast } from "@/components/UndoToast";
import { useArchiveProject, useDeleteProject, useProject, useProjectSlug, useUpdateProject, type Project } from "@/api/core";
import { useRepos } from "@/api/github";
import { ConnectRepoModal } from "@/pages/repos/shared";
import { VaultCard } from "./slots/VaultCard";
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, PageSpinner, Select, Textarea } from "@/components";

/**
 * Project settings: General, Members and sharing (a link), GitHub (connect a repo), Advanced
 * (closed: storage and the project folder) and the Danger zone. Rules for agents and connecting
 * an agent are on the Agents page; data locations are on the Data page.
 */
export default function ProjectSettingsPage() {
  const slug = useProjectSlug();
  const { data: project, isLoading, error } = useProject(slug);
  if (isLoading) return <PageSpinner />;
  if (!project) return <ErrorBox error={error} />;
  const isOwner = project.my_role === "owner";
  return (
    <div className="max-w-3xl space-y-6">
      <PageHeader
        title="Project settings"
        description={isOwner ? "Name, visibility and more. Members and roles are in Members and sharing." : "Only owners can change these settings. Editors can edit the Start here text on Home."}
      />
      <GeneralCard project={project} />
      <ShortcutCard to={`/p/${slug}/settings/sharing`} icon={<Share2 size={16} />} title={`Members and sharing · ${project.member_count}`}>
        {isOwner ? "Add members, set roles, invite people, and share parts of the project with a link." : "See who is in this project and their roles."}
      </ShortcutCard>
      <GitHubCard slug={slug} canWrite={project.can_write} />
      {/* storage and the project folder are for people who can change the project */}
      {project.can_write && (
      <details className="group rounded-lg border border-line bg-surface shadow-xs">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-4 py-3 text-sm font-semibold text-fg [&::-webkit-details-marker]:hidden">
          Advanced
          <ChevronDown size={16} className="text-muted transition-transform group-open:rotate-180" aria-hidden />
        </summary>
        <div className="space-y-4 border-t border-line p-4">
          <p className="text-sm text-muted">Storage, and the project folder: pull and push with git, update the file format, rebuild the index.</p>
          <StorageCard slug={slug} />
          <VaultCard projectSlug={slug} />
        </div>
      </details>
      )}
      {isOwner && <DangerZone project={project} />}
    </div>
  );
}

/** GitHub: the connected repos and "Connect a repo" (editors). The repos open on the Code page. */
function GitHubCard({ slug, canWrite }: { slug: string; canWrite: boolean }) {
  const repos = useRepos(slug);
  const [connecting, setConnecting] = useState(false);
  const items = repos.data ?? [];
  return (
    <Card
      id="github"
      className="scroll-mt-20"
      title={
        <span className="inline-flex items-center gap-2">
          <FolderGit2 size={16} aria-hidden /> GitHub
        </span>
      }
      actions={
        canWrite && (
          <Button size="sm" icon={<Plus size={14} />} onClick={() => setConnecting(true)}>
            Connect a repo
          </Button>
        )
      }
    >
      <ErrorBox error={repos.error} />
      {items.length === 0 ? (
        <p className="text-sm text-muted">No repos yet. Connect a repo to see its issues and commits in Cairn, and to create GitHub issues from tasks, issues and decisions.</p>
      ) : (
        <ul className="divide-y divide-line text-sm">
          {items.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-3 py-2">
              <Link to={r.cairn_url} className="min-w-0 truncate font-medium text-fg hover:text-accent">
                <span className="font-normal text-muted">{r.owner}/</span>
                {r.name}
              </Link>
              <span className="shrink-0 text-meta text-muted">{r.counts.open_issues} open issues</span>
            </li>
          ))}
        </ul>
      )}
      {canWrite && <ConnectRepoModal slug={slug} open={connecting} onClose={() => setConnecting(false)} />}
    </Card>
  );
}

function ShortcutCard({ to, icon, title, children }: { to: string; icon: React.ReactNode; title: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="group block rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong hover:shadow-sm">
      <div className="flex items-center gap-2 font-medium text-fg group-hover:text-accent">
        {icon}
        {title}
      </div>
      <p className="mt-1 text-sm text-muted">{children}</p>
    </Link>
  );
}

// ---------------------------------------------------------------- storage (PLAN A6)

type Storage = { attachments_bytes: number; files_bytes: number; used_bytes: number; max_project_mb: number; my_bytes: number; max_user_mb: number };

/** "12.4 MB" from bytes. */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/** One line: how much space the project uses, against the server limit (members only). */
function StorageCard({ slug }: { slug: string }) {
  const q = useQuery({ queryKey: ["project", slug, "storage"], queryFn: () => api.get<Storage>(`/projects/${slug}/storage`), retry: false, staleTime: 60_000 });
  if (!q.data) return null;
  const s = q.data;
  const limit = s.max_project_mb > 0 ? s.max_project_mb * 1024 * 1024 : 0;
  const share = limit ? Math.min(1, s.used_bytes / limit) : 0;
  const tone = share >= 0.9 ? "bg-danger" : share >= 0.75 ? "bg-warn" : "bg-accent";
  return (
    <section aria-label="Storage" className="rounded-card border border-line bg-surface p-4 shadow-xs" data-storage-line>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="flex items-center gap-2 text-sm font-medium text-fg">
          <HardDrive size={15} className="text-muted" aria-hidden />
          Storage: {formatBytes(s.used_bytes)}
          {limit ? ` of ${formatBytes(limit)} used` : " used"}
        </p>
        <p className="text-meta text-muted">
          Attachments {formatBytes(s.attachments_bytes)} · Project files {formatBytes(s.files_bytes)}
          {s.max_user_mb > 0 && <> · Your uploads in all projects: {formatBytes(s.my_bytes)} of {formatBytes(s.max_user_mb * 1024 * 1024)}</>}
        </p>
      </div>
      {limit > 0 && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-subtle" role="meter" aria-label="Storage used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}>
          <div className={clsx("h-full rounded-full", tone)} style={{ width: `${Math.max(share * 100, s.used_bytes > 0 ? 1 : 0)}%` }} />
        </div>
      )}
      {share >= 0.9 && <p className="mt-2 text-meta text-danger">Almost full. Delete old attachments, or ask the person who runs this server for more space.</p>}
    </section>
  );
}

// ---------------------------------------------------------------- general

function GeneralCard({ project }: { project: Project }) {
  const navigate = useNavigate();
  const update = useUpdateProject(project.slug);
  const isOwner = project.my_role === "owner";
  const initial = { name: project.name, description: project.description, slug: project.slug, visibility: project.visibility };
  const [form, setForm] = useState(initial);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setForm({ name: project.name, description: project.description, slug: project.slug, visibility: project.visibility });
  }, [project.name, project.description, project.slug, project.visibility]);

  const changes: Partial<typeof form> = {};
  for (const k of Object.keys(form) as (keyof typeof form)[]) if (form[k] !== initial[k]) (changes as Record<string, string>)[k] = form[k];
  const dirty = Object.keys(changes).length > 0;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!dirty) return;
    update.mutate(changes, {
      onSuccess: (p) => {
        setSaved(true);
        setTimeout(() => setSaved(false), 2500);
        if (p.slug !== project.slug) navigate(`/p/${p.slug}/settings`, { replace: true });
      },
    });
  };

  if (!isOwner) {
    return (
      <Card title="General">
        <dl className="grid gap-3 text-sm sm:grid-cols-[8rem_1fr]">
          <dt className="text-muted">Name</dt>
          <dd className="text-fg">{project.name}</dd>
          <dt className="text-muted">Description</dt>
          <dd className="text-fg">{project.description || "—"}</dd>
          <dt className="text-muted">Visibility</dt>
          <dd>{project.visibility === "public" ? <Badge icon={<Globe size={11} />}>public</Badge> : <Badge icon={<Lock size={11} />}>private</Badge>}</dd>
        </dl>
      </Card>
    );
  }

  return (
    <Card title="General">
      <form onSubmit={submit} className="space-y-4">
        <Input label="Name" required maxLength={200} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <Textarea label="Description" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <Input
          label="Short name"
          hint={isOwner ? "Used in links: /p/short-name. Old links stop working when you change it." : "Only owners can change this."}
          value={form.slug}
          disabled={!isOwner}
          required
          pattern="[a-z0-9][a-z0-9\-]*[a-z0-9]"
          onChange={(e) => setForm({ ...form, slug: e.target.value.toLowerCase() })}
        />
        <Select
          label="Visibility"
          hint={isOwner ? (form.visibility === "public" ? "Anyone, also people without an account, can read this project. Only members can change it." : "Only members can see this project.") : "Only owners can change this."}
          value={form.visibility}
          disabled={!isOwner}
          onChange={(e) => setForm({ ...form, visibility: e.target.value as Project["visibility"] })}
          options={[
            { value: "private", label: "Private: only members can see it" },
            { value: "public", label: "Public: anyone can read it" },
          ]}
        />
        <ErrorBox error={update.error} />
        <div className="flex items-center justify-end gap-3">
          {saved && <span className="text-sm text-ok">Saved.</span>}
          {dirty && (
            <Button onClick={() => setForm(initial)} variant="ghost">
              Reset
            </Button>
          )}
          <Button type="submit" variant="primary" disabled={!dirty} loading={update.isPending}>
            Save changes
          </Button>
        </div>
      </form>
    </Card>
  );
}

// ---------------------------------------------------------------- danger zone

function DangerZone({ project }: { project: Project }) {
  const navigate = useNavigate();
  const del = useDeleteProject(project.slug);
  const archive = useArchiveProject(project.slug);
  const archived = !!project.archived_at;
  const undoToast = useUndoToast();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const close = () => {
    setOpen(false);
    setTyped("");
    del.reset();
  };
  return (
    <section className="rounded-lg border border-danger/40 bg-surface shadow-xs">
      <h3 className="border-b border-danger/30 px-4 py-2.5 text-sm font-semibold text-danger">Danger zone</h3>
      <div className="flex flex-col gap-3 border-b border-line p-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm font-medium text-fg">{archived ? "Unarchive this project" : "Archive this project"}</p>
          <p className="text-sm text-muted">
            {archived
              ? "The project is read-only now. Unarchive it so members can add and change things again."
              : "Makes the project read-only. Nothing is deleted, and you can unarchive it at any time."}
          </p>
          <ErrorBox error={archive.error} className="mt-2" />
        </div>
        <Button
          icon={archived ? <ArchiveRestore size={15} /> : <Archive size={15} />}
          loading={archive.isPending}
          onClick={() =>
            archive.mutate(!archived, {
              onSuccess: () =>
                undoToast({
                  message: archived ? "Project unarchived" : "Project archived. It is read-only now.",
                  undo: () => archive.mutateAsync(archived),
                }),
            })
          }
          className="shrink-0"
        >
          {archived ? "Unarchive" : "Archive"}
        </Button>
      </div>
      <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm font-medium text-fg">Delete this project</p>
          <p className="text-sm text-muted">Deletes everything in it: ideas, questions, results, tasks, docs, the log and attachments. This cannot be undone.</p>
        </div>
        <Button variant="danger" icon={<Trash2 size={15} />} onClick={() => setOpen(true)} className="shrink-0">
          Delete project
        </Button>
      </div>
      <Modal
        open={open}
        onClose={close}
        title="Delete this project?"
        size="sm"
        footer={
          <>
            <Button onClick={close}>Cancel</Button>
            <Button
              variant="danger"
              disabled={typed !== project.slug}
              loading={del.isPending}
              onClick={() => del.mutate(undefined, { onSuccess: () => navigate("/", { replace: true }) })}
            >
              Delete forever
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">
          This deletes <span className="font-medium text-fg">{project.name}</span> and everything in it for all {project.member_count} members.
        </p>
        <Input
          label={
            <>
              Type <code className="rounded bg-subtle px-1">{project.slug}</code> to confirm
            </>
          }
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          autoComplete="off"
          wrapperClassName="mt-4"
        />
        <ErrorBox error={del.error} className="mt-3" />
      </Modal>
    </section>
  );
}
