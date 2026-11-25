import clsx from "clsx";
import { Bot, Check, Copy, KeyRound, PencilLine, ScrollText, TriangleAlert } from "lucide-react";
import { useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { ACCESS_HINTS, ACCESS_LABELS, AGENT_KIND_LABELS, EXPIRY_CHOICES, accessOf, useAgentRules, useSaveAgentRules, type Access, type ApiToken, type ApiTokenCreated } from "@/api/agents";
import { useProjects } from "@/api/core";
import { Badge, Button, ButtonLink, Card, ErrorBox, formatDate, Markdown, Modal, PageSpinner, Select, Textarea } from "@/components";

// ---------------------------------------------------------------- copy

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall back below */
  }
  try {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(el);
    return ok;
  } catch {
    return false;
  }
}

export function CopyButton({ text, label = "Copy", className }: { text: string; label?: string; className?: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  return (
    <Button
      size="sm"
      variant="ghost"
      className={className}
      icon={state === "done" ? <Check size={14} /> : <Copy size={14} />}
      onClick={async () => {
        const ok = await copyText(text);
        setState(ok ? "done" : "failed");
        window.setTimeout(() => setState("idle"), 1800);
      }}
      aria-label={`${label} to clipboard`}
    >
      {state === "done" ? "Copied" : state === "failed" ? "Select and copy" : label}
    </Button>
  );
}

/** A code snippet with a title bar and a copy button. Scrolls sideways inside itself on phones. */
export function CodeBlock({ code, title, className }: { code: string; title?: ReactNode; className?: string }) {
  return (
    <div className={clsx("min-w-0 overflow-hidden rounded-lg border border-line bg-subtle", className)}>
      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-1.5">
        <span className="truncate text-xs font-medium text-muted">{title}</span>
        <CopyButton text={code} />
      </div>
      <pre tabIndex={0} role="region" aria-label={typeof title === "string" ? `${title} (code)` : "Code"} className="overflow-x-auto px-3 py-2.5 text-meta leading-relaxed text-fg focus-visible:outline-2 focus-visible:outline-accent">
        <code className="font-mono whitespace-pre">{code}</code>
      </pre>
    </div>
  );
}

// ---------------------------------------------------------------- names (0.2.0)

/** The account page (/agents): every agent and token, across projects. */
export const ACCOUNT_TITLE = "Agents and tokens (all projects)";
/** The project page (/p/:slug/agents) and its sidebar footer entry. */
export const PROJECT_TITLE = "Agents & tokens";

/** Who a token acts as, in plain words: "Personal (acts as you)" or "<agent> (agent, for you)". */
export function tokenWho(token: Pick<ApiToken, "agent">): string {
  return token.agent ? `${token.agent.name} (agent, for you)` : "Personal (acts as you)";
}

export function TokenWho({ token, icon }: { token: Pick<ApiToken, "agent">; icon?: boolean }) {
  if (!token.agent) return <span className="text-muted">{tokenWho(token)}</span>;
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      {icon && <Bot size={14} className="shrink-0 text-violet" aria-hidden />}
      <span className="truncate">{tokenWho(token)}</span>
    </span>
  );
}

// ---------------------------------------------------------------- agent look

export function AgentIcon({ size = 32 }: { size?: number }) {
  return (
    <span className="inline-flex shrink-0 items-center justify-center rounded-lg bg-violet-soft text-violet" style={{ width: size, height: size }}>
      <Bot size={size * 0.55} aria-hidden />
    </span>
  );
}

export function KindBadge({ kind }: { kind: string }) {
  return <Badge tone="violet">{AGENT_KIND_LABELS[kind] ?? kind}</Badge>;
}

export function ScopeBadges({ scopes }: { scopes: string[] }) {
  const access = accessOf(scopes);
  if (access === "write") return <Badge tone="accent" title={ACCESS_HINTS.write}>Full access</Badge>;
  if (access === "log") return <Badge tone="info" title={ACCESS_HINTS.log}>Log work</Badge>;
  return <Badge tone="neutral" title={ACCESS_HINTS.read}>Read only</Badge>;
}

/** Where a token works and until when: "All projects" or the slugs, and the expiry. */
export function TokenLimits({ token }: { token: Pick<ApiToken, "projects" | "expires_at"> }) {
  const projects = token.projects;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
      <span title={projects && projects.length ? projects.join(", ") : undefined}>
        {projects && projects.length ? (projects.length === 1 ? projects[0] : `${projects.length} projects`) : "All projects"}
      </span>
      <span aria-hidden>·</span>
      {token.expires_at ? (
        new Date(token.expires_at).getTime() < Date.now() ? (
          <span className="text-danger">expired</span>
        ) : (
          <span>expires {formatDate(token.expires_at)}</span>
        )
      ) : (
        <span>never expires</span>
      )}
    </span>
  );
}

export type TokenChoice = { project: string; access: Access; expiry: string };

/** The three choices for a new token: projects, access, expiry. `project` "" = all projects. */
export function TokenOptions({ value, onChange, fixedProject }: { value: TokenChoice; onChange: (v: TokenChoice) => void; fixedProject?: string | null }) {
  const projects = useProjects("mine");
  const items = projects.data?.items ?? [];
  const projectOptions = [
    ...(fixedProject && !items.some((p) => p.slug === fixedProject) ? [{ value: fixedProject, label: fixedProject }] : []),
    ...items.map((p) => ({ value: p.slug, label: `Only ${p.name}` })),
    { value: "", label: "All my projects" },
  ];
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <Select
        label="Projects"
        value={value.project}
        onChange={(e) => onChange({ ...value, project: e.target.value })}
        options={projectOptions}
        hint="A token for one project cannot see the others."
      />
      <Select
        label="Access"
        value={value.access}
        onChange={(e) => onChange({ ...value, access: e.target.value as Access })}
        options={(Object.keys(ACCESS_LABELS) as Access[]).map((a) => ({ value: a, label: ACCESS_LABELS[a] }))}
        hint={ACCESS_HINTS[value.access]}
      />
      <Select
        label="Expires"
        value={value.expiry}
        onChange={(e) => onChange({ ...value, expiry: e.target.value })}
        options={EXPIRY_CHOICES.map((c) => ({ value: c.value, label: c.label }))}
        hint="You can revoke it at any time."
      />
    </div>
  );
}

// ---------------------------------------------------------------- the token we just created

/**
 * The last token created in this browser tab, kept only in memory (never in the URL or storage),
 * so the "Connect" page can put it into the snippets right after it was created.
 */
let lastToken: ApiTokenCreated | null = null;
const listeners = new Set<() => void>();

export function rememberToken(token: ApiTokenCreated | null) {
  lastToken = token;
  listeners.forEach((l) => l());
}

export function useLastToken(): ApiTokenCreated | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => lastToken,
  );
}

/** Shows a new token once, with a copy button and a clear warning. */
export function TokenRevealModal({ token, onClose, connectTo }: { token: ApiTokenCreated | null; onClose: () => void; connectTo?: string }) {
  return (
    <Modal
      open={!!token}
      onClose={onClose}
      title="Your new token"
      footer={
        <>
          {connectTo && (
            <ButtonLink to={connectTo} variant="secondary" onClick={onClose}>
              Connect this agent
            </ButtonLink>
          )}
          <Button variant="primary" onClick={onClose}>
            I saved it
          </Button>
        </>
      }
    >
      {token && (
        <div className="space-y-4">
          <div className="flex gap-2.5 rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
            <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
            <p>Copy this token now. For your safety, Cairn shows it only once. Treat it like a password.</p>
          </div>
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <KeyRound size={15} className="text-muted" aria-hidden />
              <span className="font-medium">{token.name}</span>
              {token.agent && <KindBadge kind={token.agent.kind} />}
              <ScopeBadges scopes={token.scopes} />
            </div>
            <CodeBlock code={token.token} title={token.agent ? `Token for ${token.agent.name}` : "Personal token"} />
          </div>
          <p className="text-xs text-muted">
            Lost it later? Create a new token and revoke this one. A revoked token stops working at once.
          </p>
        </div>
      )}
    </Modal>
  );
}

/** A numbered step on the connect page. */
export function StepSection({ n, title, description, children }: { n: number; title: ReactNode; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex min-w-0 gap-3 sm:gap-4">
      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-sm font-semibold text-accent" aria-hidden>
        {n}
      </div>
      <div className="min-w-0 flex-1 space-y-3 pb-2">
        <div>
          <h2 className="text-base font-semibold text-fg">{title}</h2>
          {description && <p className="mt-0.5 text-sm text-muted">{description}</p>}
        </div>
        {children}
      </div>
    </section>
  );
}

/** The project's "Rules for agents": every agent reads them first (briefing). */
export function AgentRulesCard({ slug }: { slug: string }) {
  const rules = useAgentRules(slug);
  const save = useSaveAgentRules(slug);
  const [draft, setDraft] = useState<string | null>(null);
  if (rules.isLoading) return <PageSpinner />;
  if (rules.error) return <ErrorBox error={rules.error} />;
  const data = rules.data;
  if (!data) return null;
  const editing = draft !== null;
  return (
    <Card
      className="min-w-0"
      title={
        <span className="inline-flex items-center gap-1.5">
          <ScrollText size={15} aria-hidden /> Rules for agents in {data.name}
        </span>
      }
      actions={
        data.can_edit && !editing ? (
          <Button size="sm" variant="ghost" icon={<PencilLine size={14} />} onClick={() => setDraft(data.agent_rules)}>
            Edit
          </Button>
        ) : undefined
      }
    >
      <p className="mb-3 text-sm text-muted">Every agent reads these rules first, when it starts a session. Keep them short: what agents may do, what they must ask first, how to name things.</p>
      {editing ? (
        <form
          className="space-y-3"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            save.mutate(draft ?? "", { onSuccess: () => setDraft(null) });
          }}
        >
          <Textarea
            label="Rules (Markdown)"
            value={draft ?? ""}
            onChange={(e) => setDraft(e.target.value)}
            rows={8}
            maxLength={20000}
            placeholder={"- Log every training run with register_run.\n- Never change the data in /store/raw.\n- Ask a question before you close an issue."}
          />
          <ErrorBox error={save.error} />
          <div className="flex gap-2">
            <Button type="button" variant="ghost" onClick={() => setDraft(null)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              Save rules
            </Button>
          </div>
        </form>
      ) : data.agent_rules ? (
        <Markdown projectSlug={slug} compact>
          {data.agent_rules}
        </Markdown>
      ) : (
        <p className="text-sm text-muted">{data.can_edit ? "No rules yet. Add a few lines so agents know how this team works." : "No rules yet."}</p>
      )}
    </Card>
  );
}
