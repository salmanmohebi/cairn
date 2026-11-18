/**
 * Small shared pieces of the sharing pages (module L): copy field, scope picker, status badges,
 * and the "make a share link" form used by the Share button and the Members & sharing page.
 */
import clsx from "clsx";
import { Check, Copy, KeyRound, Link2, MessageSquare } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import type { Role } from "@/api/core";
import {
  COMMENT_SCOPE,
  ROLE_INFO,
  SECTION_LABELS,
  SECTIONS,
  copyText,
  useCreateShare,
  type InviteStatus,
  type Section,
  type ShareCreated,
  type ShareStatus,
  type ShareTarget,
} from "@/api/sharing";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { Select } from "@/components/Select";

/** A read-only field with a link and a Copy button. */
export function CopyField({ value, label, hint }: { value: string; label?: ReactNode; hint?: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await copyText(value)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };
  return (
    <div>
      {label && <p className="mb-1 text-sm font-medium text-fg">{label}</p>}
      <div className="flex gap-2">
        <input
          readOnly
          value={value}
          onFocus={(e) => e.currentTarget.select()}
          aria-label={typeof label === "string" ? label : "Link"}
          className="h-9 min-w-0 flex-1 rounded-md border border-line bg-subtle px-3 font-mono text-xs text-fg"
        />
        <Button type="button" onClick={copy} icon={copied ? <Check size={15} /> : <Copy size={15} />} className="shrink-0">
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

/** Choose the parts of a project a guest may see (+ "can comment"). */
export function ScopePicker({ value, onChange }: { value: string[]; onChange: (scopes: string[]) => void }) {
  const has = (s: string) => value.includes(s);
  const toggle = (s: string) => onChange(has(s) ? value.filter((x) => x !== s) : [...value, s]);
  const refs = value.filter((s) => s.includes(":"));
  return (
    <fieldset>
      <legend className="mb-1 text-sm font-medium text-fg">What can the guest see?</legend>
      <p className="mb-2 text-xs text-muted">Guests see only these parts. Everything else stays hidden, also in search and the activity feed.</p>
      <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 sm:grid-cols-3">
        {SECTIONS.map((s) => (
          <label key={s} className="flex items-center gap-2 text-sm text-fg">
            <input type="checkbox" className="accent-accent" checked={has(s)} onChange={() => toggle(s)} />
            {SECTION_LABELS[s]}
          </label>
        ))}
      </div>
      {refs.length > 0 && <p className="mt-2 text-xs text-muted">Also {refs.length} single item{refs.length === 1 ? "" : "s"}.</p>}
      <label className="mt-3 flex items-center gap-2 text-sm text-fg">
        <input type="checkbox" className="accent-accent" checked={has(COMMENT_SCOPE)} onChange={() => toggle(COMMENT_SCOPE)} />
        <MessageSquare size={14} className="text-muted" /> Can comment on what they see
      </label>
    </fieldset>
  );
}

export function RoleSelect({ value, onChange, roles, className, label }: { value: Role; onChange: (r: Role) => void; roles: Role[]; className?: string; label?: string }) {
  return (
    <Select
      aria-label={label ?? "Role"}
      label={label}
      value={value}
      onChange={(e) => onChange(e.target.value as Role)}
      options={roles.map((r) => ({ value: r, label: `${ROLE_INFO[r].label}: ${ROLE_INFO[r].help.toLowerCase()}` }))}
      wrapperClassName={className}
    />
  );
}

export function ShareStatusBadge({ status }: { status: ShareStatus | InviteStatus }) {
  const tone = status === "active" || status === "pending" ? "ok" : status === "revoked" ? "danger" : "neutral";
  const label = { active: "active", pending: "waiting", used: "used", expired: "expired", revoked: "stopped" }[status];
  return <Badge tone={tone}>{label}</Badge>;
}

const EXPIRY_OPTIONS = [
  { value: "", label: "Never" },
  { value: "1", label: "In 1 day" },
  { value: "7", label: "In 7 days" },
  { value: "30", label: "In 30 days" },
  { value: "90", label: "In 90 days" },
];

/** The options of a new share link: comments, expiry, password; creates the link. */
export function ShareForm({
  slug,
  target,
  defaultTitle,
  onCreated,
  extra,
}: {
  slug: string;
  target: ShareTarget | null;
  defaultTitle?: string;
  onCreated: (s: ShareCreated) => void;
  extra?: ReactNode;
}) {
  const create = useCreateShare(slug);
  const [title, setTitle] = useState(defaultTitle ?? "");
  const [comments, setComments] = useState(false);
  const [expiry, setExpiry] = useState("30");
  const [usePassword, setUsePassword] = useState(false);
  const [password, setPassword] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!target) return;
    create.mutate(
      {
        title: title.trim(),
        target,
        allow_comments: comments,
        expires_in_days: expiry ? Number(expiry) : null,
        password: usePassword && password ? password : null,
      },
      { onSuccess: onCreated },
    );
  };
  return (
    <form onSubmit={submit} className="space-y-4">
      {extra}
      <Input label="Title" placeholder={defaultTitle || "What people see at the top"} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} hint="Optional. People who open the link see it." />
      <div className="grid gap-3 sm:grid-cols-2">
        <Select label="Link stops working" value={expiry} onChange={(e) => setExpiry(e.target.value)} options={EXPIRY_OPTIONS} />
        <div className="space-y-2 pt-1 sm:pt-6">
          <label className="flex items-center gap-2 text-sm text-fg">
            <input type="checkbox" className="accent-accent" checked={comments} onChange={(e) => setComments(e.target.checked)} />
            <MessageSquare size={14} className="text-muted" /> People can comment
          </label>
          <label className="flex items-center gap-2 text-sm text-fg">
            <input type="checkbox" className="accent-accent" checked={usePassword} onChange={(e) => setUsePassword(e.target.checked)} />
            <KeyRound size={14} className="text-muted" /> Needs a password
          </label>
        </div>
      </div>
      {usePassword && (
        <Input label="Password" type="text" autoComplete="off" minLength={4} required value={password} onChange={(e) => setPassword(e.target.value)} hint="Tell it to people another way (not in the same message as the link)." />
      )}
      {comments && <p className="rounded-md bg-subtle px-3 py-2 text-xs text-muted">Visitors type a name to comment. Their comments are marked as external. Members see them like other comments.</p>}
      <ErrorBox error={create.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" icon={<Link2 size={15} />} loading={create.isPending} disabled={!target}>
          Make link
        </Button>
      </div>
    </form>
  );
}

/** Pick one section (for a section share). */
export function SectionSelect({ value, onChange, className }: { value: Section; onChange: (s: Section) => void; className?: string }) {
  return (
    <Select
      label="Part of the project"
      value={value}
      onChange={(e) => onChange(e.target.value as Section)}
      options={SECTIONS.map((s) => ({ value: s, label: SECTION_LABELS[s] }))}
      wrapperClassName={clsx(className)}
    />
  );
}
