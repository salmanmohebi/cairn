import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Bot, CalendarDays, Download, KeyRound, LogOut, MonitorSmartphone, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate } from "react-router";
import { api, apiUrl } from "@/api/client";
import { qk, useMe, useProjects } from "@/api/core";
import { FollowButton } from "@/components/FollowButton";
import { useUpdateMe } from "@/api/overview";
import { Avatar, Badge, Button, Card, EmptyState, ErrorBox, Input, Modal, PageHeader, PageSpinner, Select, Spinner, TimeAgo, formatDate, typeLabel } from "@/components";
import { useLite } from "@/layout/lite";
import { SwitchTrack } from "@/layout/LiteSwitch";
import { CopyButton } from "@/pages/agents/shared";
import { GitHubTokenCard } from "./slots/GitHubTokenCard";
import { WandbKeyCard } from "./slots/WandbKeyCard";

/** Account settings: name, password, sessions, calendar link, what you follow, your data. */
export default function UserSettingsPage() {
  const { data: me, isLoading } = useMe();
  if (isLoading) return <PageSpinner />;
  if (!me?.user) return <Navigate to="/login?next=/settings" replace />;
  const user = me.user;
  return (
    <div className="max-w-2xl space-y-6">
      <PageHeader title="Account settings" description="Your name, password, sessions, calendar link and your data." />
      <div className="flex items-center gap-3">
        <Avatar name={user.name} size={44} />
        <div className="min-w-0">
          <p className="truncate font-medium text-fg">{user.name}</p>
          <p className="truncate text-sm text-muted">
            {user.email} · member since {formatDate(user.created_at)}
          </p>
        </div>
        {user.is_admin && <Badge tone="accent">admin</Badge>}
      </div>
      {me.agent && (
        <ErrorBox error={`You are signed in as the agent ${me.agent.name}. Agents cannot change the account.`} />
      )}
      <LiteCard />
      <NameCard name={user.name} />
      <PasswordCard />
      {!me.agent && <SessionsCard />}
      {/* v2 slots: GitHub token (K), W&B key (O) */}
      <GitHubTokenCard />
      <WandbKeyCard />
      {!me.agent && <CalendarCard />}
      <FollowsCard />
      <Link to="/agents" className="group flex items-start gap-3 rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong hover:shadow-sm">
        <Bot size={18} className="mt-0.5 text-muted" />
        <div>
          <p className="font-medium text-fg group-hover:text-accent">Agents and API tokens</p>
          <p className="text-sm text-muted">Create tokens for your agents and the CLI, and revoke them.</p>
        </div>
      </Link>
      {!me.agent && <YourDataCard />}
      <p className="text-center text-xs text-muted">
        <Link to="/privacy" className="hover:text-fg hover:underline">
          Privacy
        </Link>
        {" · "}
        <Link to="/terms" className="hover:text-fg hover:underline">
          Terms of use
        </Link>
      </p>
    </div>
  );
}

/** The "Cairn Lite" switch (layout/lite.ts), the same as in the sidebar and the account menu. */
function LiteCard() {
  const [lite, setLite] = useLite();
  return (
    <Card title="View">
      <div className="flex items-start justify-between gap-4">
        <div id="lite-desc" className="min-w-0 text-sm text-muted">
          <p className="font-medium text-fg">Cairn Lite</p>
          <p className="mt-0.5">
            A simple view with the main parts only: Home, Ideas, Tasks, Meetings, Decisions, Data, Experiments and Docs, and notes next to the text. Turn it off to see every part of Cairn. Your data is
            the same in both views. Saved in this browser.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={lite}
          aria-label="Cairn Lite"
          aria-describedby="lite-desc"
          onClick={() => setLite(!lite)}
          className="mt-1 shrink-0 rounded-full p-1"
        >
          <SwitchTrack on={lite} decorative className="scale-125" />
        </button>
      </div>
    </Card>
  );
}

function NameCard({ name }: { name: string }) {
  const update = useUpdateMe();
  const [value, setValue] = useState(name);
  const [saved, setSaved] = useState(false);
  useEffect(() => setValue(name), [name]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    update.mutate(
      { name: value.trim() },
      {
        onSuccess: () => {
          setSaved(true);
          setTimeout(() => setSaved(false), 2500);
        },
      },
    );
  };
  return (
    <Card title="Profile">
      <form onSubmit={submit} className="space-y-4">
        <Input label="Name" hint="Shown next to everything you and your agents do." required maxLength={200} value={value} onChange={(e) => setValue(e.target.value)} autoComplete="name" />
        <ErrorBox error={update.error} />
        <div className="flex items-center justify-end gap-3">
          {saved && <span className="text-sm text-ok">Saved.</span>}
          <Button type="submit" variant="primary" disabled={!value.trim() || value.trim() === name} loading={update.isPending}>
            Save name
          </Button>
        </div>
      </form>
    </Card>
  );
}

function PasswordCard() {
  const update = useUpdateMe();
  const [form, setForm] = useState({ current: "", next: "", repeat: "" });
  const [revokeTokens, setRevokeTokens] = useState(false);
  const [done, setDone] = useState<null | { revoked: boolean }>(null);
  const mismatch = form.repeat.length > 0 && form.next !== form.repeat;
  const tooShort = form.next.length > 0 && form.next.length < 8;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (mismatch || tooShort) return;
    update.mutate(
      { password: form.next, current_password: form.current, revoke_tokens: revokeTokens },
      {
        onSuccess: () => {
          setForm({ current: "", next: "", repeat: "" });
          setDone({ revoked: revokeTokens });
          setRevokeTokens(false);
        },
      },
    );
  };
  return (
    <Card title="Password">
      <form onSubmit={submit} className="space-y-4">
        <Input
          label="Current password"
          type="password"
          required
          autoComplete="current-password"
          value={form.current}
          onChange={(e) => {
            setDone(null);
            setForm({ ...form, current: e.target.value });
          }}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label="New password"
            type="password"
            required
            minLength={8}
            autoComplete="new-password"
            value={form.next}
            error={tooShort ? "At least 8 characters." : undefined}
            onChange={(e) => setForm({ ...form, next: e.target.value })}
          />
          <Input
            label="Repeat new password"
            type="password"
            required
            autoComplete="new-password"
            value={form.repeat}
            error={mismatch ? "The two passwords are not the same." : undefined}
            onChange={(e) => setForm({ ...form, repeat: e.target.value })}
          />
        </div>
        <p className="text-sm text-muted">Changing your password signs you out in all other browsers. This browser stays signed in.</p>
        <label className="flex items-start gap-2 text-sm text-fg">
          <input
            type="checkbox"
            className="mt-0.5 accent-[var(--color-accent)]"
            checked={revokeTokens}
            onChange={(e) => setRevokeTokens(e.target.checked)}
          />
          <span>
            Also revoke all my API tokens
            <span className="block text-muted">Do this if a token may have leaked. Your agents and the CLI will need new tokens.</span>
          </span>
        </label>
        <ErrorBox error={update.error} />
        {done && (
          <p role="status" className="rounded-md border border-ok/30 bg-ok-soft px-3 py-2 text-sm text-ok">
            Password changed. You are signed out in all other browsers.
            {done.revoked && (
              <>
                {" "}All your API tokens were revoked. <Link to="/agents" className="font-medium underline">Create new tokens</Link>.
              </>
            )}
          </p>
        )}
        <div className="flex items-center justify-end gap-3">
          <Button type="submit" variant="primary" icon={<KeyRound size={15} />} disabled={!form.current || !form.next || mismatch || tooShort} loading={update.isPending}>
            Change password
          </Button>
        </div>
      </form>
    </Card>
  );
}

type MyFollow = { id: string; project_slug: string; target_type: string | null; target_id: string | null; title: string; url: string };

/** Projects and things you follow (you get notifications for them). */
function FollowsCard() {
  const { data, isLoading, error } = useQuery({ queryKey: ["follows", "mine"], queryFn: () => api.get<MyFollow[]>("/follows") });
  return (
    <Card title={`Following${data ? ` · ${data.length}` : ""}`} flush>
      {isLoading && (
        <div className="flex justify-center p-4">
          <Spinner />
        </div>
      )}
      {error && <ErrorBox error={error} className="m-4" />}
      {data && data.length === 0 && (
        <EmptyState icon={<Bell />} title="You follow nothing yet" className="py-6">
          Use the Follow button on a project or on any page to get notified about it.
        </EmptyState>
      )}
      {data && data.length > 0 && (
        <ul className="divide-y divide-line">
          {data.map((f) => (
            <li key={f.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div className="min-w-0">
                <Link to={f.url} className="block truncate text-sm font-medium text-fg hover:text-accent">
                  {f.title}
                </Link>
                <p className="truncate text-xs text-muted">
                  {f.target_type ? `${typeLabel(f.target_type)} in ${f.project_slug}` : "whole project"}
                </p>
              </div>
              <FollowButton projectSlug={f.project_slug} targetType={f.target_type ?? undefined} targetId={f.target_id ?? undefined} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// --------------------------------------------------------------------------- sessions (PLAN C6)

type SessionRow = { id: string; created_at: string; expires_at: string; current: boolean };

/** Where you are logged in. "Log out everywhere else" ends all other browser sessions. */
function SessionsCard() {
  const qc = useQueryClient();
  const sessions = useQuery({ queryKey: ["me", "sessions"], queryFn: () => api.get<SessionRow[]>("/me/sessions") });
  const [ended, setEnded] = useState<number | null>(null);
  const revokeAll = useMutation({
    mutationFn: () => api.post<{ ended: number }>("/me/sessions/revoke-all"),
    onSuccess: (r) => {
      setEnded(r.ended);
      qc.invalidateQueries({ queryKey: ["me", "sessions"] });
    },
  });
  const endOne = useMutation({
    mutationFn: (id: string) => api.del(`/me/sessions/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me", "sessions"] }),
  });
  const rows = sessions.data ?? [];
  const others = rows.filter((r) => !r.current).length;
  return (
    <Card
      title={`Sessions${sessions.data ? ` · ${rows.length}` : ""}`}
      actions={
        others > 0 && (
          <Button size="sm" icon={<LogOut size={14} />} loading={revokeAll.isPending} onClick={() => revokeAll.mutate()}>
            Log out everywhere else
          </Button>
        )
      }
      flush
    >
      {sessions.isLoading && (
        <div className="flex justify-center p-4">
          <Spinner />
        </div>
      )}
      <ErrorBox error={sessions.error || revokeAll.error || endOne.error} className="m-4" />
      {ended !== null && (
        <p role="status" className="mx-4 mt-3 text-sm text-ok">
          {ended === 0 ? "No other sessions were open." : `Logged out in ${ended} other ${ended === 1 ? "browser" : "browsers"}.`}
        </p>
      )}
      {rows.length > 0 && (
        <ul className="divide-y divide-line">
          {rows.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div className="flex min-w-0 items-center gap-3">
                <MonitorSmartphone size={16} className="shrink-0 text-muted" aria-hidden />
                <div className="min-w-0">
                  <p className="text-sm text-fg">
                    Logged in <TimeAgo date={r.created_at} />
                    {r.current && (
                      <Badge tone="accent" className="ml-2">
                        this browser
                      </Badge>
                    )}
                  </p>
                  <p className="text-xs text-muted">Ends {formatDate(r.expires_at)} if not used</p>
                </div>
              </div>
              {!r.current && (
                <Button size="sm" variant="ghost" loading={endOne.isPending && endOne.variables === r.id} onClick={() => endOne.mutate(r.id)}>
                  Log out
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// --------------------------------------------------------------------------- calendar feed (PLAN C5)

type FeedRow = { id: string; project: string | null; project_name: string | null; created_at: string; url?: string | null; webcal_url?: string | null };

/** A private calendar link: your due tasks, paper deadlines and meetings in your calendar app. */
function CalendarCard() {
  const qc = useQueryClient();
  const feeds = useQuery({ queryKey: ["me", "calendar-feeds"], queryFn: () => api.get<FeedRow[]>("/me/calendar-feeds") });
  const projects = useProjects("mine");
  const [project, setProject] = useState("");
  const [fresh, setFresh] = useState<FeedRow | null>(null);
  const create = useMutation({
    mutationFn: () => api.post<FeedRow>("/me/calendar-feeds", { project: project || null }),
    onSuccess: (f) => {
      setFresh(f);
      qc.invalidateQueries({ queryKey: ["me", "calendar-feeds"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api.del(`/me/calendar-feeds/${id}`),
    onSuccess: (_r, id) => {
      if (fresh?.id === id) setFresh(null);
      qc.invalidateQueries({ queryKey: ["me", "calendar-feeds"] });
    },
  });
  const memberProjects = (projects.data?.items ?? []).filter((p) => p.my_role && p.my_role !== "guest");
  const rows = feeds.data ?? [];
  return (
    <Card title="Calendar">
      <div className="space-y-4">
        <p className="text-sm text-muted">
          Subscribe in your calendar app (Google Calendar, Outlook, Apple Calendar) to see your tasks with a due date, paper deadlines and meetings. The link is
          private: anyone who has it can see these dates.
        </p>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <Select
            label="Which projects"
            wrapperClassName="min-w-0 flex-1"
            value={project}
            onChange={(e) => setProject(e.target.value)}
            options={[{ value: "", label: "All my projects" }, ...memberProjects.map((p) => ({ value: p.slug, label: p.name }))]}
          />
          <Button icon={<CalendarDays size={15} />} loading={create.isPending} onClick={() => create.mutate()}>
            Make a calendar link
          </Button>
        </div>
        <ErrorBox error={create.error || revoke.error || feeds.error} />
        {fresh?.url && (
          <div role="status" className="space-y-2 rounded-md border border-ok/30 bg-ok-soft p-3 text-sm">
            <p className="font-medium text-fg">Copy this link now. It is shown only once.</p>
            <div className="flex min-w-0 items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded bg-surface px-2 py-1 text-xs">{fresh.url}</code>
              <CopyButton text={fresh.url} label="Copy link" />
            </div>
            <p className="text-muted">
              In your calendar app choose “Subscribe to calendar” or “From URL” and paste it.
              {fresh.webcal_url && (
                <>
                  {" "}
                  Or{" "}
                  <a href={fresh.webcal_url} className="font-medium text-accent underline">
                    open it in your calendar app
                  </a>
                  .
                </>
              )}
            </p>
          </div>
        )}
        {rows.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line">
            {rows.map((f) => (
              <li key={f.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                <span className="min-w-0 truncate text-fg">
                  {f.project_name ?? "All my projects"} <span className="text-muted">· made {formatDate(f.created_at)}</span>
                </span>
                <Button size="sm" variant="ghost" loading={revoke.isPending && revoke.variables === f.id} onClick={() => revoke.mutate(f.id)}>
                  Turn off
                </Button>
              </li>
            ))}
          </ul>
        )}
        {rows.length > 0 && <p className="text-xs text-muted">Making a new link for the same projects turns the old one off.</p>}
      </div>
    </Card>
  );
}

// --------------------------------------------------------------------------- your data (PLAN C6)

/** Download my data, and delete the account. */
function YourDataCard() {
  const [deleting, setDeleting] = useState(false);
  return (
    <Card title="Your data">
      <div className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="font-medium text-fg">Download my data</p>
            <p className="text-sm text-muted">One JSON file with your profile, projects, agents and everything you and your agents added.</p>
          </div>
          <a href={apiUrl("/me/export")} download className="inline-flex shrink-0 items-center gap-2 rounded-md border border-line bg-surface px-3 py-1.5 text-sm font-medium text-fg shadow-xs hover:bg-subtle">
            <Download size={15} aria-hidden /> Download
          </a>
        </div>
        <div className="flex flex-col gap-3 border-t border-line pt-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="font-medium text-fg">Delete account</p>
            <p className="text-sm text-muted">Removes your name, e-mail and access. Your past work stays in the projects as “Former member”.</p>
          </div>
          <Button variant="danger" className="shrink-0" icon={<Trash2 size={15} />} onClick={() => setDeleting(true)}>
            Delete account
          </Button>
        </div>
      </div>
      <DeleteAccountModal open={deleting} onClose={() => setDeleting(false)} />
    </Card>
  );
}

function DeleteAccountModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const del = useMutation({
    mutationFn: () => api.post("/me/delete", { password }),
    onSuccess: () => {
      qc.setQueryData(qk.me, { user: null, agent: null, scopes: ["read"] });
      qc.clear();
      navigate("/", { replace: true });
    },
  });
  const ready = password.length > 0 && confirm.trim().toLowerCase() === "delete";
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) del.mutate();
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Delete your account?"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" type="submit" form="delete-account-form" disabled={!ready} loading={del.isPending}>
            Delete my account
          </Button>
        </>
      }
    >
      <form id="delete-account-form" onSubmit={submit} className="space-y-4 text-sm">
        <ul className="list-disc space-y-1 pl-5 text-fg">
          <li>You are logged out everywhere, and your API tokens and agents stop working.</li>
          <li>You leave all projects. Your name and e-mail are removed.</li>
          <li>What you wrote stays in the projects, shown as “Former member”. The project log cannot be changed.</li>
          <li>This cannot be undone. Download your data first if you want a copy.</li>
        </ul>
        <p className="text-muted">If you are the only owner of a project, make another member an owner first.</p>
        <Input label="Your password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <Input label='Type "delete" to confirm' required value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
        <ErrorBox error={del.error} />
      </form>
    </Modal>
  );
}
