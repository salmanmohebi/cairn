import { useQuery } from "@tanstack/react-query";
import { Bell, Bot, KeyRound } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate } from "react-router";
import { api } from "@/api/client";
import { useMe } from "@/api/core";
import { FollowButton } from "@/components/FollowButton";
import { useUpdateMe } from "@/api/overview";
import { Avatar, Badge, Button, Card, EmptyState, ErrorBox, Input, PageHeader, PageSpinner, Spinner, formatDate } from "@/components";
import { GitHubTokenCard } from "./slots/GitHubTokenCard";
import { WandbKeyCard } from "./slots/WandbKeyCard";

/** Account settings: name, password and the things you follow. */
export default function UserSettingsPage() {
  const { data: me, isLoading } = useMe();
  if (isLoading) return <PageSpinner />;
  if (!me?.user) return <Navigate to="/login?next=/settings" replace />;
  const user = me.user;
  return (
    <div className="max-w-2xl space-y-6">
      <PageHeader title="Account settings" description="Your name, password and what you follow." />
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
      <NameCard name={user.name} />
      <PasswordCard />
      {/* v2 slots: GitHub token (K), W&B key (O) */}
      <GitHubTokenCard />
      <WandbKeyCard />
      <FollowsCard />
      <Link to="/agents" className="group flex items-start gap-3 rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong hover:shadow-sm">
        <Bot size={18} className="mt-0.5 text-muted" />
        <div>
          <p className="font-medium text-fg group-hover:text-accent">Agents and API tokens</p>
          <p className="text-sm text-muted">Create tokens for your agents and the CLI, and revoke them.</p>
        </div>
      </Link>
    </div>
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
                  {f.target_type ? `${f.target_type} in ${f.project_slug}` : "whole project"}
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
