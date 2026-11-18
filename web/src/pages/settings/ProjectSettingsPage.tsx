import { Archive, ArchiveRestore, Bot, Globe, Lock, LogOut, MapPin, Share2, Trash2, UserPlus } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { useMe, useMembers, useProject, useProjectSlug, type Member, type Project, type Role } from "@/api/core";
import { useAddMember, useArchiveProject, useDeleteProject, useRemoveMember, useUpdateMember, useUpdateProject } from "@/api/overview";
import { ImportCard } from "./ImportCard";
import { VaultCard } from "./slots/VaultCard";
import { Avatar, Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, PageSpinner, Select, Textarea, TimeAgo } from "@/components";

const ROLE_OPTIONS = [
  { value: "viewer", label: "Viewer: can read" },
  { value: "editor", label: "Editor: can add and change things" },
  { value: "owner", label: "Owner: also members and settings" },
];

/** Project settings: general info, members and roles, locations, danger zone. */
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
        description={isOwner ? "Name, visibility, members and roles." : "Only owners can change the settings. Editors can edit the Start here text on the Overview."}
      />
      <GeneralCard project={project} />
      <MembersCard project={project} />
      <div className="grid gap-4 sm:grid-cols-2">
        <ShortcutCard to={`/p/${slug}/settings/sharing`} icon={<Share2 size={16} />} title="Members and sharing">
          Invite people, set roles, and share parts of the project with a link.
        </ShortcutCard>
        <ShortcutCard to={`/p/${slug}/locations`} icon={<MapPin size={16} />} title="Data locations">
          Where your data lives (clusters, buckets, shares) and how to reach it.
        </ShortcutCard>
        <ShortcutCard to={`/p/${slug}/agents/connect`} icon={<Bot size={16} />} title="Connect an agent">
          Let Claude Code, Codex or another agent log steps and read this project.
        </ShortcutCard>
      </div>
      {project.can_write && <ImportCard slug={slug} />}
      <VaultCard projectSlug={slug} />
      {isOwner && <DangerZone project={project} />}
    </div>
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

// ---------------------------------------------------------------- members

function MembersCard({ project }: { project: Project }) {
  const slug = project.slug;
  const navigate = useNavigate();
  const { data: me } = useMe();
  const { data: members, isLoading, error } = useMembers(slug);
  const add = useAddMember(slug);
  const updateRole = useUpdateMember(slug);
  const remove = useRemoveMember(slug);
  const isOwner = project.my_role === "owner";
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("editor");
  const [confirm, setConfirm] = useState<Member | null>(null);

  const invite = (e: FormEvent) => {
    e.preventDefault();
    add.mutate({ email: email.trim(), role }, { onSuccess: () => setEmail("") });
  };
  const doRemove = () => {
    if (!confirm) return;
    const self = confirm.user.id === me?.user?.id;
    remove.mutate(confirm.user.id, {
      onSuccess: () => {
        setConfirm(null);
        if (self) navigate(project.visibility === "public" ? `/p/${slug}` : "/");
      },
    });
  };

  return (
    <Card title={`Members${members ? ` · ${members.length}` : ""}`} flush>
      {isOwner && (
        <form onSubmit={invite} className="flex flex-col gap-2 border-b border-line p-4 sm:flex-row sm:items-end">
          <Input
            label="Add a member"
            type="email"
            required
            placeholder="name@example.org"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            wrapperClassName="flex-1"
            hint="They need a Cairn account first."
          />
          <Select aria-label="Role" value={role} onChange={(e) => setRole(e.target.value as Role)} options={ROLE_OPTIONS.map((o) => ({ value: o.value, label: o.value }))} className="sm:mb-[22px] sm:w-28!" />
          <Button type="submit" variant="primary" icon={<UserPlus size={15} />} loading={add.isPending} className="sm:mb-[22px]">
            Add
          </Button>
        </form>
      )}
      <div className="px-4">
        <ErrorBox error={error ?? add.error ?? updateRole.error} className="mt-3" />
      </div>
      {isLoading ? (
        <PageSpinner />
      ) : (
        <ul className="divide-y divide-line">
          {members?.map((m) => {
            const self = m.user.id === me?.user?.id;
            return (
              <li key={m.user.id} className="flex items-center gap-2 px-4 py-3 sm:gap-3">
                <Avatar name={m.user.name} size={28} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-fg">
                    {m.user.name} {self && <span className="text-xs font-normal text-muted">(you)</span>}
                  </p>
                  <p className="truncate text-xs text-muted">
                    {project.my_role && <>{m.email} · </>}joined <TimeAgo date={m.created_at} />
                  </p>
                </div>
                {isOwner ? (
                  <Select
                    aria-label={`Role of ${m.user.name}`}
                    value={m.role}
                    disabled={updateRole.isPending}
                    onChange={(e) => updateRole.mutate({ userId: m.user.id, role: e.target.value as Role })}
                    options={ROLE_OPTIONS.map((o) => ({ value: o.value, label: o.value }))}
                    className="h-8 w-28! shrink-0 text-xs"
                  />
                ) : (
                  <Badge tone={m.role === "owner" ? "accent" : "neutral"}>{m.role}</Badge>
                )}
                {(isOwner || self) && me?.user && (
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={self ? "Leave the project" : `Remove ${m.user.name}`}
                    title={self ? "Leave the project" : `Remove ${m.user.name}`}
                    icon={self ? <LogOut size={14} /> : <Trash2 size={14} />}
                    onClick={() => setConfirm(m)}
                  >
                    <span className="sr-only sm:not-sr-only">{self ? "Leave" : "Remove"}</span>
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <p className="border-t border-line px-4 py-2.5 text-xs text-muted">Viewers can read. Editors can add and change things. Owners also manage members, visibility and deletion.</p>
      <Modal
        open={!!confirm}
        onClose={() => {
          setConfirm(null);
          remove.reset();
        }}
        title={confirm?.user.id === me?.user?.id ? "Leave this project?" : `Remove ${confirm?.user.name}?`}
        size="sm"
        footer={
          <>
            <Button onClick={() => setConfirm(null)}>Cancel</Button>
            <Button variant="danger" loading={remove.isPending} onClick={doRemove}>
              {confirm?.user.id === me?.user?.id ? "Leave" : "Remove"}
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">
          {confirm?.user.id === me?.user?.id
            ? "You lose access to this project unless it is public. An owner can add you again."
            : "They lose access to this project. What they wrote stays."}
        </p>
        <ErrorBox error={remove.error} className="mt-3" />
      </Modal>
    </Card>
  );
}

// ---------------------------------------------------------------- danger zone

function DangerZone({ project }: { project: Project }) {
  const navigate = useNavigate();
  const del = useDeleteProject(project.slug);
  const archive = useArchiveProject(project.slug);
  const archived = !!project.archived_at;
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
          onClick={() => archive.mutate(!archived)}
          className="shrink-0"
        >
          {archived ? "Unarchive" : "Archive"}
        </Button>
      </div>
      <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm font-medium text-fg">Delete this project</p>
          <p className="text-sm text-muted">Deletes everything in it: ideas, discussions, results, tasks, docs, the log and attachments. This cannot be undone.</p>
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
