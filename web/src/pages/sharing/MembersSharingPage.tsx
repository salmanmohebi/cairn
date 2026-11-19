import { Eye, KeyRound, Link2, LogOut, MailPlus, MessageSquare, Pencil, Settings2, Trash2, UserPlus, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { useMe, useProject, useProjectSlug, type Project, type Role } from "@/api/core";
import {
  PUBLIC_GUEST_NOTE,
  ROLE_INFO,
  describeScopes,
  describeTarget,
  useAddMemberV2,
  useCreateInvite,
  useDeleteShare,
  useInvites,
  useMembersV2,
  useRemoveMemberV2,
  useRevokeInvite,
  useRevokeShare,
  useShares,
  useSharingSettings,
  useUpdateMemberV2,
  useUpdateShare,
  useUpdateSharingSettings,
  type InviteCreated,
  type MemberInvite,
  type MemberV2,
  type Section,
  type Share,
  type ShareCreated,
  type ShareTarget,
} from "@/api/sharing";
import { Avatar, Badge, Button, Card, EmptyState, ErrorBox, Input, Modal, PageHeader, PageSpinner, Select, TimeAgo, actorName } from "@/components";
import { CopyField, ItemsPicker, RoleSelect, ScopePicker, SectionSelect, ShareForm, ShareStatusBadge } from "./parts";

const ALL_ROLES: Role[] = ["owner", "editor", "commenter", "viewer", "guest"];

/** Settings → Members and sharing: members and roles, invites, share links (SPEC-V2 L). */
export default function MembersSharingPage() {
  const slug = useProjectSlug();
  const { data: project, isLoading, error } = useProject(slug);
  const { data: settings } = useSharingSettings(slug);
  if (isLoading) return <PageSpinner />;
  if (!project) return <ErrorBox error={error} />;
  const isOwner = project.my_role === "owner";
  return (
    <div className="max-w-4xl space-y-6">
      <PageHeader
        title="Members and sharing"
        breadcrumbs={[{ label: "Settings", to: `/p/${slug}/settings` }, { label: "Members and sharing" }]}
        description="Who is in this project and what they can do. Invite people, or share parts of the project with a link."
      />
      {project.archived_at && (
        <p className="rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-fg">This project is archived. You cannot invite people or make new links until an owner unarchives it.</p>
      )}
      <MembersCard project={project} publicProject={!!settings?.project_public || project.visibility === "public"} />
      {settings?.can_invite && (
        <InvitesCard project={project} roles={settings.roles_i_can_invite} smtp={settings.smtp_enabled} publicProject={!!settings.project_public || project.visibility === "public"} />
      )}
      {(settings?.can_share || isOwner) && <SharesCard project={project} canShare={!!settings?.can_share} />}
      {isOwner && settings && <RulesCard slug={slug} editorsCanInvite={settings.editors_can_invite} editorsCanShare={settings.editors_can_share} />}
      {!settings?.can_invite && !settings?.can_share && !isOwner && (
        <p className="text-sm text-muted">
          Only owners
          {project.my_role === "editor" ? " (and editors, when an owner allows it)" : ""} can invite people and make share links.
        </p>
      )}
    </div>
  );
}

/** Guest scopes do not limit reading in a public project (everyone reads all of it). */
function PublicGuestNote({ className }: { className?: string }) {
  return <p className={`rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-fg ${className ?? ""}`}>{PUBLIC_GUEST_NOTE}</p>;
}

// ---------------------------------------------------------------- members

function MembersCard({ project, publicProject }: { project: Project; publicProject: boolean }) {
  const slug = project.slug;
  const navigate = useNavigate();
  const { data: me } = useMe();
  const { data: members, isLoading, error } = useMembersV2(slug);
  const update = useUpdateMemberV2(slug);
  const remove = useRemoveMemberV2(slug);
  const isOwner = project.my_role === "owner";
  const [confirm, setConfirm] = useState<MemberV2 | null>(null);
  const [editScopes, setEditScopes] = useState<MemberV2 | null>(null);
  const [adding, setAdding] = useState(false);
  const guestsUnlimited = (members ?? []).some((m) => m.role === "guest" && (m.scopes_apply === false || publicProject));
  const counts = (members ?? []).reduce<Record<string, number>>((acc, m) => ({ ...acc, [m.role]: (acc[m.role] ?? 0) + 1 }), {});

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
    <Card
      title={
        <span className="inline-flex items-center gap-2">
          <Users size={16} /> Members{members ? ` · ${members.length}` : ""}
        </span>
      }
      actions={
        isOwner && !project.archived_at ? (
          <Button size="sm" icon={<UserPlus size={14} />} onClick={() => setAdding(true)}>
            Add by email
          </Button>
        ) : undefined
      }
      flush
    >
      {members && members.length > 0 && (
        <div className="flex flex-wrap gap-1.5 border-b border-line px-4 py-2.5">
          {ALL_ROLES.filter((r) => counts[r]).map((r) => (
            <Badge key={r} tone={r === "owner" ? "accent" : r === "guest" ? "violet" : "neutral"}>
              {counts[r]} {ROLE_INFO[r].label.toLowerCase()}
              {counts[r] === 1 ? "" : "s"}
            </Badge>
          ))}
        </div>
      )}
      {guestsUnlimited && <PublicGuestNote className="mx-4 mt-3" />}
      <div className="px-4">
        <ErrorBox error={error ?? update.error} className="mt-3" />
      </div>
      {isLoading ? (
        <PageSpinner />
      ) : (
        <ul className="divide-y divide-line">
          {members?.map((m) => {
            const self = m.user.id === me?.user?.id;
            return (
              <li key={m.user.id} className="flex flex-wrap items-center gap-2 px-4 py-3 sm:flex-nowrap sm:gap-3">
                <Avatar name={m.user.name} size={28} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-fg">
                    {m.user.name} {self && <span className="text-xs font-normal text-muted">(you)</span>}
                    {m.handle && <span className="ml-1 text-xs font-normal text-muted">@{m.handle}</span>}
                  </p>
                  <p className="truncate text-xs text-muted">
                    {m.email && <>{m.email} · </>}joined <TimeAgo date={m.created_at} />
                  </p>
                  {m.role === "guest" && (
                    <p className="mt-0.5 truncate text-xs text-muted">
                      Sees: {describeScopes(m.scopes)}
                      {(m.scopes_apply === false || publicProject) && (
                        <span className="ml-1 text-warn" title={PUBLIC_GUEST_NOTE}>
                          (not a limit here: the project is public)
                        </span>
                      )}
                      {isOwner && (
                        <button type="button" className="ml-2 inline-flex items-center gap-1 text-accent hover:underline" onClick={() => setEditScopes(m)}>
                          <Pencil size={11} /> change
                        </button>
                      )}
                    </p>
                  )}
                </div>
                {isOwner ? (
                  <Select
                    aria-label={`Role of ${m.user.name}`}
                    value={m.role}
                    disabled={update.isPending}
                    onChange={(e) => {
                      const role = e.target.value as Role;
                      if (role === "guest") setEditScopes({ ...m, role });
                      else update.mutate({ userId: m.user.id, role });
                    }}
                    options={ALL_ROLES.map((r) => ({ value: r, label: ROLE_INFO[r].label }))}
                    className="h-8 w-32! shrink-0 text-xs"
                  />
                ) : (
                  <Badge tone={m.role === "owner" ? "accent" : m.role === "guest" ? "violet" : "neutral"}>{ROLE_INFO[m.role]?.label ?? m.role}</Badge>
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
      <dl className="grid gap-x-4 gap-y-1 border-t border-line px-4 py-3 text-xs text-muted sm:grid-cols-[6rem_1fr]">
        {ALL_ROLES.map((r) => (
          <div key={r} className="contents">
            <dt className="font-medium text-fg">{ROLE_INFO[r].label}</dt>
            <dd>{ROLE_INFO[r].help}.</dd>
          </div>
        ))}
      </dl>
      {adding && <AddMemberModal slug={slug} publicProject={publicProject} onClose={() => setAdding(false)} />}
      {editScopes && (
        <ScopesModal
          slug={slug}
          publicProject={publicProject}
          member={editScopes}
          busy={update.isPending}
          error={update.error}
          onClose={() => {
            setEditScopes(null);
            update.reset();
          }}
          onSave={(scopes) => update.mutate({ userId: editScopes.user.id, role: "guest", scopes }, { onSuccess: () => setEditScopes(null) })}
        />
      )}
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
          {confirm?.user.id === me?.user?.id ? "You lose access to this project unless it is public. An owner can add you again." : "They lose access to this project. What they wrote stays."}
        </p>
        <ErrorBox error={remove.error} className="mt-3" />
      </Modal>
    </Card>
  );
}

function AddMemberModal({ slug, publicProject, onClose }: { slug: string; publicProject: boolean; onClose: () => void }) {
  const add = useAddMemberV2(slug);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("editor");
  const [scopes, setScopes] = useState<string[]>([]);
  const [made, setMade] = useState<MemberInvite | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate({ email: email.trim(), role, scopes: role === "guest" ? scopes : [] }, { onSuccess: setMade });
  };
  if (made)
    return (
      <Modal open onClose={onClose} title="Invite created" size="md">
        <div className="space-y-4">
          <p className="text-sm">{made.message}</p>
          {made.emailed && <p className="rounded-md bg-ok-soft px-3 py-2 text-sm text-fg">We sent the invite to {made.email}.</p>}
          {made.email_error && <p className="rounded-md bg-warn-soft px-3 py-2 text-sm text-fg">{made.email_error}</p>}
          <CopyField value={made.url} label="Invite link" hint="Copy it now: for safety it is shown only once. Only this email can use it." />
          <div className="flex justify-end">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      </Modal>
    );
  return (
    <Modal open onClose={onClose} title="Add a member" size="md">
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Email"
          type="email"
          required
          placeholder="name@example.org"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          hint="Cairn makes an invite link for this email. They join with it, with or without an account."
        />
        <RoleSelect label="Role" value={role} onChange={setRole} roles={ALL_ROLES} />
        {role === "guest" && publicProject && <PublicGuestNote />}
        {role === "guest" && <ScopePicker slug={slug} value={scopes} onChange={setScopes} />}
        <ErrorBox error={add.error} />
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={add.isPending} disabled={role === "guest" && !scopes.some((s) => s !== "comment")}>
            Add
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function ScopesModal({
  slug,
  member,
  publicProject,
  onClose,
  onSave,
  busy,
  error,
}: {
  slug: string;
  member: MemberV2;
  publicProject: boolean;
  onClose: () => void;
  onSave: (scopes: string[]) => void;
  busy: boolean;
  error: unknown;
}) {
  const [scopes, setScopes] = useState<string[]>(member.scopes ?? []);
  return (
    <Modal
      open
      onClose={onClose}
      title={`What can ${member.user.name} see?`}
      size="md"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={busy} disabled={!scopes.some((s) => s !== "comment")} onClick={() => onSave(scopes)}>
            Save
          </Button>
        </>
      }
    >
      {publicProject && <PublicGuestNote className="mb-3" />}
      <ScopePicker slug={slug} value={scopes} onChange={setScopes} />
      <ErrorBox error={error} className="mt-3" />
    </Modal>
  );
}

// ---------------------------------------------------------------- invites

function InvitesCard({ project, roles, smtp, publicProject }: { project: Project; roles: Role[]; smtp: boolean; publicProject: boolean }) {
  const slug = project.slug;
  const { data: invites, isLoading, error } = useInvites(slug);
  const revoke = useRevokeInvite(slug);
  const [open, setOpen] = useState(false);
  return (
    <Card
      title={
        <span className="inline-flex items-center gap-2">
          <MailPlus size={16} /> Invites
        </span>
      }
      actions={
        !project.archived_at ? (
          <Button size="sm" variant="primary" icon={<MailPlus size={14} />} onClick={() => setOpen(true)}>
            Invite people
          </Button>
        ) : undefined
      }
      flush
    >
      <p className="border-b border-line px-4 py-2.5 text-sm text-muted">
        An invite link lets people join, also when they have no account yet
        {smtp ? "" : ". This server sends no emails: copy the link and send it yourself"}.
      </p>
      <div className="px-4">
        <ErrorBox error={error ?? revoke.error} className="mt-3" />
      </div>
      {isLoading ? (
        <PageSpinner />
      ) : invites && invites.length > 0 ? (
        <ul className="divide-y divide-line">
          {invites.map((i) => (
            <li key={i.id} className="flex flex-wrap items-center gap-2 px-4 py-3 text-sm sm:flex-nowrap">
              <div className="min-w-0 flex-1">
                <p className="truncate text-fg">
                  <span className="font-medium">{ROLE_INFO[i.role]?.label ?? i.role}</span>
                  {i.email ? <> for {i.email}</> : <> · anyone with the link</>}
                </p>
                <p className="truncate text-xs text-muted">
                  by {actorName(i.created_by)} · <TimeAgo date={i.created_at} />
                  {i.expires_at && (
                    <>
                      {" "}
                      · ends <TimeAgo date={i.expires_at} />
                    </>
                  )}
                  {i.max_uses ? ` · used ${i.uses} of ${i.max_uses}` : ` · used ${i.uses} times`}
                  {i.role === "guest" && <> · sees {describeScopes(i.scopes)}</>}
                </p>
              </div>
              <ShareStatusBadge status={i.status} />
              <Button size="sm" variant="ghost" icon={<Trash2 size={14} />} loading={revoke.isPending && revoke.variables === i.id} onClick={() => revoke.mutate(i.id)}>
                Cancel
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState className="m-4" title="No open invites">
          Invite people to join with a role you choose.
        </EmptyState>
      )}
      {open && <InviteModal slug={slug} roles={roles} smtp={smtp} publicProject={publicProject} onClose={() => setOpen(false)} />}
    </Card>
  );
}

function InviteModal({ slug, roles, smtp, publicProject, onClose }: { slug: string; roles: Role[]; smtp: boolean; publicProject: boolean; onClose: () => void }) {
  const create = useCreateInvite(slug);
  const [role, setRole] = useState<Role>(roles.includes("editor") ? "editor" : roles[0]);
  const [email, setEmail] = useState("");
  const [scopes, setScopes] = useState<string[]>(["results"]);
  const [days, setDays] = useState("14");
  const [uses, setUses] = useState("1");
  const [created, setCreated] = useState<InviteCreated | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ role, email: email.trim() || null, scopes: role === "guest" ? scopes : [], expires_in_days: Number(days), max_uses: uses ? Number(uses) : null }, { onSuccess: setCreated });
  };
  return (
    <Modal open onClose={onClose} title={created ? "Invite link ready" : "Invite people"} size="md">
      {created ? (
        <div className="space-y-4">
          {created.emailed && <p className="rounded-md bg-ok-soft px-3 py-2 text-sm text-fg">We sent the invite to {created.email}.</p>}
          {created.email_error && <p className="rounded-md bg-warn-soft px-3 py-2 text-sm text-fg">{created.email_error}</p>}
          {created.warning && <p className="rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-fg">{created.warning}</p>}
          <CopyField value={created.url} label="Invite link" hint="Copy it now: for safety it is shown only once. You can cancel it at any time." />
          <div className="flex justify-end">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <RoleSelect label="Role" value={role} onChange={setRole} roles={roles} />
          {role === "guest" && publicProject && <PublicGuestNote />}
          {role === "guest" && <ScopePicker slug={slug} value={scopes} onChange={setScopes} />}
          <Input
            label="Email (optional)"
            type="email"
            placeholder="name@example.org"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            hint={email ? `Only this email can use the link.${smtp ? " We also send it by email." : ""}` : "Leave empty to make a link for anyone you give it to."}
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <Select
              label="Link stops working"
              value={days}
              onChange={(e) => setDays(e.target.value)}
              options={[
                { value: "1", label: "In 1 day" },
                { value: "7", label: "In 7 days" },
                { value: "14", label: "In 14 days" },
                { value: "30", label: "In 30 days" },
                { value: "90", label: "In 90 days" },
              ]}
            />
            <Select
              label="How many people"
              value={uses}
              onChange={(e) => setUses(e.target.value)}
              options={[
                { value: "1", label: "One person" },
                { value: "5", label: "Up to 5" },
                { value: "25", label: "Up to 25" },
                { value: "", label: "No limit" },
              ]}
            />
          </div>
          <ErrorBox error={create.error} />
          <div className="flex justify-end gap-2">
            <Button type="button" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" icon={<Link2 size={15} />} loading={create.isPending} disabled={role === "guest" && !scopes.some((s) => s !== "comment")}>
              Make invite link
            </Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------- share links

function SharesCard({ project, canShare }: { project: Project; canShare: boolean }) {
  const slug = project.slug;
  const { data: shares, isLoading, error } = useShares(slug);
  const [open, setOpen] = useState(false);
  const [showStopped, setShowStopped] = useState(false);
  const list = (shares ?? []).filter((s) => showStopped || s.status === "active");
  const stoppedCount = (shares ?? []).length - (shares ?? []).filter((s) => s.status === "active").length;
  return (
    <Card
      title={
        <span className="inline-flex items-center gap-2">
          <Link2 size={16} /> Share links
        </span>
      }
      actions={
        canShare ? (
          <Button size="sm" icon={<Link2 size={14} />} onClick={() => setOpen(true)}>
            New share link
          </Button>
        ) : undefined
      }
      flush
    >
      <p className="border-b border-line px-4 py-2.5 text-sm text-muted">
        People without an account can open a share link. They see only what you share: one part of the project, or items you pick by hand. To share one item, you can also use the{" "}
        <span className="font-medium text-fg">Share</span> button on its page.
      </p>
      <div className="px-4">
        <ErrorBox error={error} className="mt-3" />
      </div>
      {isLoading ? (
        <PageSpinner />
      ) : list.length > 0 ? (
        <ul className="divide-y divide-line">
          {list.map((s) => (
            <ShareRow key={s.id} slug={slug} share={s} isOwner={project.my_role === "owner"} />
          ))}
        </ul>
      ) : (
        <EmptyState className="m-4" title={showStopped ? "No share links" : "No active share links"}>
          Share a document, a result or a part of the project with people outside it.
        </EmptyState>
      )}
      {stoppedCount > 0 && (
        <div className="border-t border-line px-4 py-2">
          <button type="button" className="text-xs text-accent hover:underline" onClick={() => setShowStopped((v) => !v)}>
            {showStopped ? "Hide stopped and expired links" : `Show ${stoppedCount} stopped or expired link${stoppedCount === 1 ? "" : "s"}`}
          </button>
        </div>
      )}
      {open && <NewShareModal slug={slug} onClose={() => setOpen(false)} />}
    </Card>
  );
}

function ShareRow({ slug, share, isOwner }: { slug: string; share: Share; isOwner: boolean }) {
  const update = useUpdateShare(slug);
  const revoke = useRevokeShare(slug);
  const del = useDeleteShare(slug);
  const [editing, setEditing] = useState(false);
  const active = share.status === "active";
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-start gap-2 sm:flex-nowrap">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-fg">{share.title}</p>
          <p className="truncate text-xs text-muted">
            {describeTarget(share)} · by {actorName(share.created_by)} · <TimeAgo date={share.created_at} />
          </p>
          {share.target.kind === "collection" && share.items.length > 0 && (
            <ul className="mt-1 flex flex-wrap gap-1" aria-label="Shared items">
              {share.items.slice(0, 8).map((it) => (
                <li key={`${it.type}:${it.id}`}>
                  <Link to={it.url} className="block max-w-48 truncate rounded bg-subtle px-1.5 text-xs text-muted hover:text-fg" title={it.title}>
                    {it.title}
                  </Link>
                </li>
              ))}
              {share.items.length > 8 && <li className="text-xs text-muted">+{share.items.length - 8} more</li>}
            </ul>
          )}
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
            <span className="inline-flex items-center gap-1">
              <Eye size={12} /> {share.views} view{share.views === 1 ? "" : "s"}
              {share.last_viewed_at && (
                <>
                  , last <TimeAgo date={share.last_viewed_at} />
                </>
              )}
            </span>
            {share.allow_comments && (
              <Badge tone="info" icon={<MessageSquare size={11} />}>
                comments
              </Badge>
            )}
            {share.has_password && <Badge icon={<KeyRound size={11} />}>password</Badge>}
            {share.expires_at && active && (
              <span>
                · ends <TimeAgo date={share.expires_at} />
              </span>
            )}
          </div>
        </div>
        <ShareStatusBadge status={share.status} />
        <div className="flex shrink-0 gap-1">
          <Button size="sm" variant="ghost" icon={<Settings2 size={14} />} onClick={() => setEditing(true)} aria-label={`Change ${share.title}`}>
            <span className="sr-only sm:not-sr-only">Change</span>
          </Button>
          {active ? (
            <Button size="sm" variant="ghost" loading={revoke.isPending} onClick={() => revoke.mutate(share.id)}>
              Stop
            </Button>
          ) : (
            isOwner && (
              <Button size="sm" variant="ghost" icon={<Trash2 size={14} />} loading={del.isPending} onClick={() => del.mutate(share.id)} aria-label="Delete link">
                <span className="sr-only sm:not-sr-only">Delete</span>
              </Button>
            )
          )}
        </div>
      </div>
      <ErrorBox error={update.error ?? revoke.error ?? del.error} className="mt-2" />
      {editing && <EditShareModal slug={slug} share={share} onClose={() => setEditing(false)} />}
    </li>
  );
}

function EditShareModal({ slug, share, onClose }: { slug: string; share: Share; onClose: () => void }) {
  const update = useUpdateShare(slug);
  const [title, setTitle] = useState(share.title);
  const [comments, setComments] = useState(share.allow_comments);
  const [expiry, setExpiry] = useState("keep");
  const [pw, setPw] = useState<"keep" | "remove" | "set">("keep");
  const [password, setPassword] = useState("");
  const save = (e: FormEvent) => {
    e.preventDefault();
    update.mutate(
      {
        id: share.id,
        title: title.trim() || undefined,
        allow_comments: comments,
        ...(expiry !== "keep" ? { expires_in_days: Number(expiry) } : {}),
        ...(pw === "remove" ? { password: "" } : pw === "set" ? { password } : {}),
      },
      { onSuccess: onClose },
    );
  };
  return (
    <Modal open onClose={onClose} title="Change the share link" size="md">
      <form onSubmit={save} className="space-y-4">
        <Input label="Title" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        <label className="flex items-center gap-2 text-sm text-fg">
          <input type="checkbox" className="accent-accent" checked={comments} onChange={(e) => setComments(e.target.checked)} />
          People can comment
        </label>
        <Select
          label="Link stops working"
          value={expiry}
          onChange={(e) => setExpiry(e.target.value)}
          hint={share.status === "expired" ? "This link has expired. Choose a new end to open it again." : undefined}
          options={[
            { value: "keep", label: share.expires_at ? "Keep the current end" : "Keep: never" },
            { value: "0", label: "Never" },
            { value: "7", label: "In 7 days" },
            { value: "30", label: "In 30 days" },
            { value: "90", label: "In 90 days" },
          ]}
        />
        <Select
          label="Password"
          value={pw}
          onChange={(e) => setPw(e.target.value as typeof pw)}
          options={[
            { value: "keep", label: share.has_password ? "Keep the password" : "Keep: no password" },
            { value: "set", label: share.has_password ? "Set a new password" : "Add a password" },
            ...(share.has_password ? [{ value: "remove", label: "Remove the password" }] : []),
          ]}
        />
        {pw === "set" && <Input label="New password" minLength={4} required autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} />}
        {share.status === "revoked" && <p className="text-xs text-muted">This link was stopped. Stopped links cannot be opened again: make a new one.</p>}
        <ErrorBox error={update.error} />
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={update.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/** A new share link: a whole part of the project, or a hand-picked collection of items. */
function NewShareModal({ slug, onClose }: { slug: string; onClose: () => void }) {
  const [kind, setKind] = useState<"section" | "collection">("section");
  const [section, setSection] = useState<Section>("results");
  const [refs, setRefs] = useState<string[]>([]);
  const [created, setCreated] = useState<ShareCreated | null>(null);
  // one picked item is a normal one-item link; more items make a collection
  const target: ShareTarget | null = kind === "section" ? { kind: "section", section } : refs.length === 0 ? null : refs.length === 1 ? { kind: "entity", refs } : { kind: "collection", refs };
  return (
    <Modal open onClose={onClose} title={created ? "Share link ready" : "New share link"} size="md">
      {created ? (
        <div className="space-y-4">
          <CopyField value={created.url} label="Your link" hint="Copy it now: for safety it is shown only once." />
          <div className="flex justify-end">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <ShareForm
          key={kind === "section" ? section : "collection"}
          slug={slug}
          target={target}
          onCreated={setCreated}
          extra={
            <>
              <fieldset>
                <legend className="mb-1.5 text-sm font-medium text-fg">What do you want to share?</legend>
                <div className="grid gap-2 sm:grid-cols-2">
                  <KindChoice checked={kind === "section"} onChange={() => setKind("section")} title="A part of the project" text="Everything in one part, also what is added later." />
                  <KindChoice checked={kind === "collection"} onChange={() => setKind("collection")} title="Items you pick" text="For example 2 results and 1 doc, in one link." />
                </div>
              </fieldset>
              {kind === "section" ? (
                <>
                  <SectionSelect value={section} onChange={setSection} />
                  <p className="text-xs text-muted">Links to other parts show as "private item".</p>
                </>
              ) : (
                <ItemsPicker
                  slug={slug}
                  value={refs}
                  onChange={setRefs}
                  label="Items to share"
                  hint={
                    refs.length === 0
                      ? "Search and add one or more items."
                      : `People see ${refs.length === 1 ? "this item" : `these ${refs.length} items`} and nothing else. Links to other items show as "private item".`
                  }
                />
              )}
            </>
          }
        />
      )}
    </Modal>
  );
}

function KindChoice({ checked, onChange, title, text }: { checked: boolean; onChange: () => void; title: string; text: string }) {
  return (
    <label className={`flex cursor-pointer gap-2 rounded-md border p-2.5 text-sm ${checked ? "border-accent bg-accent-soft" : "border-line hover:bg-subtle"}`}>
      <input type="radio" name="share-kind" className="mt-0.5 accent-accent" checked={checked} onChange={onChange} />
      <span>
        <span className="block font-medium text-fg">{title}</span>
        <span className="block text-xs text-muted">{text}</span>
      </span>
    </label>
  );
}

// ---------------------------------------------------------------- rules (owners)

function RulesCard({ slug, editorsCanInvite, editorsCanShare }: { slug: string; editorsCanInvite: boolean; editorsCanShare: boolean }) {
  const update = useUpdateSharingSettings(slug);
  return (
    <Card title="Who can invite and share">
      <div className="space-y-3">
        <label className="flex items-start gap-2 text-sm text-fg">
          <input type="checkbox" className="mt-0.5 accent-accent" checked={editorsCanInvite} disabled={update.isPending} onChange={(e) => update.mutate({ editors_can_invite: e.target.checked })} />
          <span>
            Editors can invite people
            <span className="block text-xs text-muted">Owners can always invite. Editors cannot invite owners.</span>
          </span>
        </label>
        <label className="flex items-start gap-2 text-sm text-fg">
          <input type="checkbox" className="mt-0.5 accent-accent" checked={editorsCanShare} disabled={update.isPending} onChange={(e) => update.mutate({ editors_can_share: e.target.checked })} />
          <span>
            Editors can make share links
            <span className="block text-xs text-muted">Share links let people without an account read what you share.</span>
          </span>
        </label>
        <ErrorBox error={update.error} />
      </div>
    </Card>
  );
}
