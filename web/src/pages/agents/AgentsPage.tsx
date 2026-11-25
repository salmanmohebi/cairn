import { Activity, Bot, ChevronDown, ChevronRight, CirclePause, CirclePlay, EllipsisVertical, KeyRound, LogIn, Pencil, Plug, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import {
  ACCESS_SCOPES,
  AGENT_KIND_LABELS,
  AGENT_KINDS,
  expiryDate,
  useAgent,
  useAgents,
  useCreateAgent,
  useCreateToken,
  useDeleteAgent,
  usePauseAgent,
  useProjectAgents,
  useRevokeToken,
  useTokens,
  useUpdateAgent,
  type Agent,
  type AgentKind,
  type ApiToken,
  type ApiTokenCreated,
  type ProjectAgent,
} from "@/api/agents";
import { errorMessage } from "@/api/client";
import { useEvents, useMe, useProject } from "@/api/core";
import {
  Badge,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  ErrorBox,
  Input,
  Menu,
  Modal,
  PageHeader,
  PageSpinner,
  Select,
  Spinner,
  Table,
  Textarea,
  TimeAgo,
  type Column,
} from "@/components";
import { SessionsSection } from "./SessionCards";
import { ACCOUNT_TITLE, AgentIcon, AgentRulesCard, KindBadge, PROJECT_TITLE, rememberToken, ScopeBadges, TokenLimits, TokenOptions, TokenRevealModal, TokenWho, tokenWho, type TokenChoice } from "./shared";

/** /agents (all my agents and tokens, all projects) and /p/:slug/agents (agents & tokens of this project). */
export default function AgentsPage() {
  const { slug } = useParams();
  return slug ? <ProjectAgentsView slug={slug} /> : <MyAgentsView />;
}

// ====================================================================== my agents

function MyAgentsView() {
  const me = useMe();
  const [creating, setCreating] = useState(false);
  const [tokenFor, setTokenFor] = useState<Agent | null | "personal">(null);
  const [editing, setEditing] = useState<Agent | null>(null);
  const [deleting, setDeleting] = useState<Agent | null>(null);
  const [revealed, setRevealed] = useState<ApiTokenCreated | null>(null);
  const loggedIn = !!me.data?.user;
  const agents = useAgents(loggedIn);

  if (me.isLoading) return <PageSpinner />;
  if (!loggedIn) {
    return (
      <>
        <PageHeader title={ACCOUNT_TITLE} />
        <EmptyState icon={<Bot />} title="Log in to manage your agents" action={<ButtonLink to="/login" variant="primary" icon={<LogIn size={16} />}>Log in</ButtonLink>}>
          Your AI agents (Claude Code, Codex, Cursor…) get their own token and act for you in your projects.
        </EmptyState>
      </>
    );
  }
  const actingAsAgent = !!me.data?.agent;

  const reveal = (t: ApiTokenCreated | null) => {
    if (!t) return;
    rememberToken(t);
    setRevealed(t);
  };

  return (
    <>
      <PageHeader
        title={ACCOUNT_TITLE}
        description="All your agents and tokens, in every project. Each agent has its own token, and everything it does shows as “agent (for you)” in the project log. For one project, open its “Agents & tokens” page."
        // one way in when there is no agent yet (the empty state); then Connect + a manual "New agent"
        actions={
          agents.data &&
          agents.data.length > 0 && (
            <>
              <Button icon={<Plus size={16} />} onClick={() => setCreating(true)} disabled={actingAsAgent}>
                New agent
              </Button>
              <ButtonLink to="/agents/connect" variant="primary" icon={<Plug size={16} />}>
                Connect an agent
              </ButtonLink>
            </>
          )
        }
      />

      <div className="space-y-8">
        <section aria-label="Agents">
          {agents.isLoading && <PageSpinner />}
          <ErrorBox error={agents.error} />
          {agents.data && agents.data.length === 0 && (
            <EmptyState
              icon={<Bot />}
              title="No agents yet"
              action={
                <ButtonLink to="/agents/connect" variant="primary" icon={<Plug size={16} />}>
                  Connect an agent
                </ButtonLink>
              }
            >
              Connect Claude Code, Codex or any MCP client with one command. It can then log steps, report issues and share results for you.
            </EmptyState>
          )}
          {agents.data && agents.data.length > 0 && (
            <div className="grid gap-3 md:grid-cols-2">
              {agents.data.map((a) => (
                <AgentCard key={a.id} agent={a} onNewToken={() => setTokenFor(a)} onEdit={() => setEditing(a)} onDelete={() => setDeleting(a)} />
              ))}
            </div>
          )}
        </section>

        <TokensSection onNewToken={() => setTokenFor("personal")} />
      </div>

      <NewAgentModal open={creating} onClose={() => setCreating(false)} onCreated={(t) => reveal(t)} />
      <NewTokenModal
        open={tokenFor !== null}
        agent={tokenFor === "personal" ? null : tokenFor}
        agents={agents.data ?? []}
        onClose={() => setTokenFor(null)}
        onCreated={(t) => reveal(t)}
      />
      <EditAgentModal agent={editing} onClose={() => setEditing(null)} />
      <DeleteAgentModal agent={deleting} onClose={() => setDeleting(null)} />
      <TokenRevealModal token={revealed} onClose={() => setRevealed(null)} connectTo={revealed?.agent ? `/agents/connect?agent=${revealed.agent.id}` : undefined} />
    </>
  );
}

function AgentCard({ agent, onNewToken, onEdit, onDelete }: { agent: Agent; onNewToken: () => void; onEdit: () => void; onDelete: () => void }) {
  const [open, setOpen] = useState(false);
  const pause = usePauseAgent();
  const paused = !!agent.paused_at;
  return (
    <Card className="min-w-0">
      <div className="flex items-start gap-3">
        <AgentIcon />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate font-semibold text-fg">{agent.name}</h3>
            <KindBadge kind={agent.kind} />
            {paused && (
              <Badge tone="warn" title="Its tokens can read but not write until you resume it.">
                Paused
              </Badge>
            )}
            {agent.token_count === 0 && <Badge tone="warn">No active token</Badge>}
          </div>
          {agent.description && <p className="mt-1 line-clamp-2 text-sm text-muted">{agent.description}</p>}
          <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
            <div>
              <dt className="sr-only">Tokens</dt>
              <dd>
                {agent.token_count} active {agent.token_count === 1 ? "token" : "tokens"}
              </dd>
            </div>
            <div>
              <dt className="sr-only">Actions</dt>
              <dd>
                {agent.event_count} {agent.event_count === 1 ? "action" : "actions"} logged
              </dd>
            </div>
            <div>
              <dt className="inline">Last active: </dt>
              <dd className="inline">{agent.last_active_at ? <TimeAgo date={agent.last_active_at} /> : "never"}</dd>
            </div>
          </dl>
        </div>
        <Menu
          label={`Actions for ${agent.name}`}
          trigger={
            <span className="rounded p-1 text-muted hover:bg-subtle hover:text-fg">
              <EllipsisVertical size={16} />
            </span>
          }
          items={[
            { label: "New token", icon: <KeyRound size={15} />, onClick: onNewToken },
            { label: "Connect", icon: <Plug size={15} />, to: `/agents/connect?agent=${agent.id}` },
            paused
              ? { label: "Resume", icon: <CirclePlay size={15} />, onClick: () => pause.mutate({ id: agent.id, paused: false }) }
              : { label: "Pause (stop writing)", icon: <CirclePause size={15} />, onClick: () => pause.mutate({ id: agent.id, paused: true }) },
            { label: "Edit", icon: <Pencil size={15} />, onClick: onEdit },
            { divider: true },
            { label: "Delete", icon: <Trash2 size={15} />, onClick: onDelete, danger: true },
          ]}
        />
      </div>
      {pause.error ? <ErrorBox error={pause.error} className="mt-2" /> : null}
      {agent.event_count > 0 && (
        <div className="mt-3 border-t border-line pt-2">
          <button type="button" onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg" aria-expanded={open}>
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            Recent activity
          </button>
          {open && <AgentActivity id={agent.id} />}
        </div>
      )}
    </Card>
  );
}

function AgentActivity({ id }: { id: string }) {
  const { data, isLoading, error } = useAgent(id);
  if (isLoading) return <Spinner className="mt-2" label="Loading…" />;
  if (error) return <ErrorBox error={error} className="mt-2" />;
  if (!data) return null;
  return (
    <div className="mt-2 space-y-3">
      {data.projects.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {data.projects.map((p) => (
            <Link key={p.slug} to={`/p/${p.slug}/agents`} className="rounded-full border border-line px-2 py-0.5 text-xs text-fg hover:bg-subtle">
              {p.name} <span className="text-muted">· {p.event_count}</span>
            </Link>
          ))}
        </div>
      )}
      <ul className="space-y-1.5">
        {data.recent_events.slice(0, 8).map((e) => (
          <li key={e.id} className="flex min-w-0 items-baseline gap-2 text-sm">
            <span className="min-w-0 flex-1 truncate text-fg" title={e.summary}>
              {e.summary}
            </span>
            <span className="hidden shrink-0 text-xs text-muted sm:inline">{e.project_slug}</span>
            <TimeAgo date={e.ts} className="shrink-0 text-xs text-muted" />
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------- tokens

function TokensSection({ onNewToken }: { onNewToken: () => void }) {
  const [showRevoked, setShowRevoked] = useState(false);
  const tokens = useTokens(showRevoked);
  const [revoking, setRevoking] = useState<ApiToken | null>(null);

  const columns: Column<ApiToken>[] = [
    {
      key: "name",
      header: "Name",
      render: (t) => (
        <div className="min-w-0">
          <div className="font-medium text-fg">{t.name}</div>
          <div className="text-xs text-muted md:hidden">
            <TokenWho token={t} />
          </div>
          <div className="mt-1 md:hidden">
            <ScopeBadges scopes={t.scopes} />
          </div>
        </div>
      ),
    },
    { key: "agent", header: "Acts as", hideOnMobile: true, render: (t) => <TokenWho token={t} icon /> },
    { key: "prefix", header: "Token", hideOnMobile: true, render: (t) => <code className="font-mono text-xs text-muted">{t.prefix}…</code> },
    { key: "scopes", header: "Access", hideOnMobile: true, render: (t) => <ScopeBadges scopes={t.scopes} /> },
    { key: "limits", header: "Where and until", hideOnMobile: true, render: (t) => <TokenLimits token={t} /> },
    {
      key: "last_used_at",
      header: "Last used",
      hideOnMobile: true,
      render: (t) => (t.last_used_at ? <TimeAgo date={t.last_used_at} /> : <span className="text-muted">never</span>),
    },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      className: "text-right",
      render: (t) =>
        t.active ? (
          <Button size="sm" variant="ghost" className="text-danger" onClick={() => setRevoking(t)}>
            Revoke
          </Button>
        ) : (
          <Badge tone="danger">Revoked</Badge>
        ),
    },
  ];

  return (
    <section aria-label="API tokens">
      <Card
        flush
        title="API tokens"
        actions={
          <>
            <label className="hidden items-center gap-1.5 text-xs text-muted sm:flex">
              <input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} className="accent-accent" />
              Show revoked
            </label>
            <Button size="sm" icon={<Plus size={14} />} onClick={onNewToken}>
              New token
            </Button>
          </>
        }
      >
        <p className="border-b border-line px-4 py-2.5 text-xs text-muted">
          Tokens let agents, the <code className="font-mono">cairn</code> CLI and scripts use Cairn as you. “Log work” adds steps, runs, draft results and comments but never closes or overwrites; “Read only” can look but never change anything. An AI agent needs an agent token.
        </p>
        {tokens.isLoading && <PageSpinner />}
        <ErrorBox error={tokens.error} className="m-4" />
        {tokens.data && (
          <Table
            columns={columns}
            rows={tokens.data}
            rowKey={(t) => t.id}
            empty={<p className="px-4 py-8 text-center text-sm text-muted">No tokens yet. Create an agent, or a personal token for the CLI.</p>}
          />
        )}
      </Card>
      <RevokeTokenModal token={revoking} onClose={() => setRevoking(null)} />
    </section>
  );
}

// ---------------------------------------------------------------------- modals

function NewAgentModal({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (t: ApiTokenCreated | null) => void }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<AgentKind>("claude-code");
  const [description, setDescription] = useState("");
  const [withToken, setWithToken] = useState(true);
  const create = useCreateAgent();

  const close = () => {
    setName("");
    setDescription("");
    setKind("claude-code");
    setWithToken(true);
    create.reset();
    onClose();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      { name: name.trim(), kind, description: description.trim(), create_token: withToken },
      {
        onSuccess: (res) => {
          close();
          onCreated(res.token);
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onClose={close}
      title="New agent"
      footer={
        <>
          <Button onClick={close}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-agent" loading={create.isPending} disabled={!name.trim()}>
            Create agent
          </Button>
        </>
      }
    >
      <form id="new-agent" onSubmit={submit} className="space-y-4">
        <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as AgentKind)} options={AGENT_KINDS.map((k) => ({ value: k, label: AGENT_KIND_LABELS[k] }))} />
        <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "custom" ? "my-agent" : kind} hint="Shown in the log, e.g. “claude-code (for you)”. Use one agent per tool or machine." required maxLength={200} />
        <Textarea label="Description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional: where it runs, what it does" rows={2} />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={withToken} onChange={(e) => setWithToken(e.target.checked)} className="accent-accent" />
          Create a token now (access: log work, all my projects)
        </label>
        <ErrorBox error={create.error} />
      </form>
    </Modal>
  );
}

/** `project`: preselect this project (the project Agents page); "" or none = all my projects. */
function NewTokenModal({
  open,
  agent,
  agents,
  project,
  onClose,
  onCreated,
}: {
  open: boolean;
  agent: Agent | null;
  agents: Agent[];
  project?: string;
  onClose: () => void;
  onCreated: (t: ApiTokenCreated) => void;
}) {
  return open ? <NewTokenForm key={agent?.id ?? "personal"} agent={agent} agents={agents} project={project} onClose={onClose} onCreated={onCreated} /> : null;
}

function NewTokenForm({ agent, agents, project, onClose, onCreated }: { agent: Agent | null; agents: Agent[]; project?: string; onClose: () => void; onCreated: (t: ApiTokenCreated) => void }) {
  const [agentId, setAgentId] = useState(agent?.id ?? "");
  const [name, setName] = useState(agent ? `${agent.name} token` : "CLI token");
  const [choice, setChoice] = useState<TokenChoice>({ project: project ?? "", access: agent ? "log" : "write", expiry: agent ? "90" : "365" });
  const chosenAgent = agents.find((a) => a.id === agentId);
  const create = useCreateToken();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      {
        name: name.trim(),
        agent_id: agentId || null,
        scopes: ACCESS_SCOPES[choice.access],
        projects: choice.project ? [choice.project] : null,
        expires_at: expiryDate(choice.expiry),
      },
      {
        onSuccess: (t) => {
          onClose();
          onCreated(t);
        },
      },
    );
  };
  return (
    <Modal
      open
      onClose={onClose}
      title="New token"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-token" loading={create.isPending} disabled={!name.trim()}>
            Create token
          </Button>
        </>
      }
    >
      <form id="new-token" onSubmit={submit} className="space-y-4">
        <Select
          label="Used by"
          value={agentId}
          onChange={(e) => setAgentId(e.target.value)}
          options={[{ value: "", label: "Me (personal token for the CLI or scripts)" }, ...agents.map((a) => ({ value: a.id, label: `${a.name} (${AGENT_KIND_LABELS[a.kind] ?? a.kind})` }))]}
          hint={
            chosenAgent
              ? `For an AI agent: its work shows as “${chosenAgent.name} (for you)”, with agent limits (it cannot change the rules for agents or manage tokens).`
              : "Acts as you: for scripts, the cairn CLI and seeding a project. For an AI agent, pick the agent."
          }
        />
        <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} hint="To recognise it later, e.g. “laptop” or “cluster”." required maxLength={200} />
        <TokenOptions value={choice} onChange={setChoice} fixedProject={project} />
        <p className="text-xs text-muted">The token can never do more than you can in a project.</p>
        <ErrorBox error={create.error} />
      </form>
    </Modal>
  );
}

function EditAgentModal({ agent, onClose }: { agent: Agent | null; onClose: () => void }) {
  return agent ? <EditAgentForm key={agent.id} agent={agent} onClose={onClose} /> : null;
}

function EditAgentForm({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const [name, setName] = useState(agent.name);
  const [kind, setKind] = useState<AgentKind>((AGENT_KINDS as readonly string[]).includes(agent.kind) ? (agent.kind as AgentKind) : "custom");
  const [description, setDescription] = useState(agent.description);
  const update = useUpdateAgent(agent.id);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    update.mutate({ name: name.trim(), kind, description: description.trim() }, { onSuccess: onClose });
  };
  return (
    <Modal
      open
      onClose={onClose}
      title={`Edit ${agent.name}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="edit-agent" loading={update.isPending} disabled={!name.trim()}>
            Save
          </Button>
        </>
      }
    >
      <form id="edit-agent" onSubmit={submit} className="space-y-4">
        <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} hint="Old log entries keep showing this agent, with its new name." />
        <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as AgentKind)} options={AGENT_KINDS.map((k) => ({ value: k, label: AGENT_KIND_LABELS[k] }))} />
        <Textarea label="Description" value={description} onChange={(e) => setDescription(e.target.value)} rows={2} />
        <ErrorBox error={update.error} />
      </form>
    </Modal>
  );
}

function DeleteAgentModal({ agent, onClose }: { agent: Agent | null; onClose: () => void }) {
  const del = useDeleteAgent();
  const [result, setResult] = useState<string | null>(null);
  const close = () => {
    setResult(null);
    del.reset();
    onClose();
  };
  return (
    <Modal
      open={!!agent}
      onClose={close}
      title={result ? "Done" : `Delete ${agent?.name ?? "agent"}?`}
      size="sm"
      footer={
        result ? (
          <Button variant="primary" onClick={close}>
            OK
          </Button>
        ) : (
          <>
            <Button onClick={close}>Cancel</Button>
            <Button variant="danger" loading={del.isPending} onClick={() => agent && del.mutate(agent.id, { onSuccess: (r) => setResult(r.detail) })}>
              Delete
            </Button>
          </>
        )
      }
    >
      {result ? (
        <p className="text-sm">{result}</p>
      ) : (
        <div className="space-y-3 text-sm">
          <p>All tokens of this agent are revoked at once, so it cannot act any more.</p>
          <p className="text-muted">If it already did work in a project, it stays in the log (the log is never rewritten) and is kept here without tokens.</p>
          {del.error && <p className="text-danger">{errorMessage(del.error)}</p>}
        </div>
      )}
    </Modal>
  );
}

function RevokeTokenModal({ token, onClose }: { token: ApiToken | null; onClose: () => void }) {
  const revoke = useRevokeToken();
  const close = () => {
    revoke.reset();
    onClose();
  };
  return (
    <Modal
      open={!!token}
      onClose={close}
      size="sm"
      title="Revoke this token?"
      footer={
        <>
          <Button onClick={close}>Cancel</Button>
          <Button variant="danger" loading={revoke.isPending} onClick={() => token && revoke.mutate(token.id, { onSuccess: close })}>
            Revoke
          </Button>
        </>
      }
    >
      <p className="text-sm">
        <span className="font-medium">{token?.name}</span> (<code className="font-mono text-xs">{token?.prefix}…</code>, {token ? tokenWho(token) : ""}) stops working at once
        {token && (!token.projects || token.projects.length !== 1) ? ", in every project it works in" : ""}. Anything using it must get a new token.
      </p>
      <ErrorBox error={revoke.error} className="mt-3" />
    </Modal>
  );
}

// ====================================================================== project agents

function ProjectAgentsView({ slug }: { slug: string }) {
  const me = useMe();
  const agents = useProjectAgents(slug);
  const project = useProject(slug);
  const loggedIn = !!me.data?.user;
  const active = agents.data?.filter((a) => a.event_count > 0) ?? [];
  const idle = agents.data?.filter((a) => a.event_count === 0) ?? [];
  // tokens (personal or for an agent): members only, and never from an agent token
  const role = project.data?.my_role;
  const canMakeToken = loggedIn && !me.data?.agent && !!role && role !== "guest";
  const myAgents = useAgents(canMakeToken);
  const [tokenFor, setTokenFor] = useState<Agent | null | "personal">(null);
  const [revealed, setRevealed] = useState<ApiTokenCreated | null>(null);

  return (
    <>
      <PageHeader
        title={PROJECT_TITLE}
        description="Connect your AI agent to this project, or make a personal token for the cairn CLI and scripts. An agent always acts for a person, and everything it does is in the project log."
        actions={
          loggedIn ? (
            <>
              {canMakeToken && (
                <Button icon={<KeyRound size={16} />} onClick={() => setTokenFor("personal")} title="A token that acts as you, for the cairn CLI and scripts">
                  New personal token
                </Button>
              )}
              <ButtonLink to={`/agents/connect?project=${slug}`} variant="primary" icon={<Plug size={16} />}>
                Connect your agent
              </ButtonLink>
            </>
          ) : undefined
        }
      />
      {agents.isLoading && <PageSpinner />}
      <ErrorBox error={agents.error} />

      {active.length > 0 && <SessionsSection slug={slug} />}

      <section className={active.length > 0 ? "mt-10" : undefined} aria-labelledby="agents-here">
        <h2 id="agents-here" className="mb-2 text-section text-fg">
          Agents in this project
        </h2>
        {agents.data && active.length === 0 && (
          <p className="rounded-card border border-dashed border-line px-4 py-5 text-sm text-muted">
            No agents have worked here yet. Connect Claude Code, Codex or any MCP client: it can then log steps, report issues, propose ideas and share results here.
          </p>
        )}
        {active.length > 0 && (
          <div className="space-y-3">
            {active.map((a) => (
              <ProjectAgentCard key={a.agent.id} slug={slug} row={a} />
            ))}
          </div>
        )}
        {idle.length > 0 && (
          <div className="mt-4">
            <p className="mb-2 text-sm text-muted">Your other agents have not done anything here yet:</p>
            <div className="flex flex-wrap gap-2">
              {idle.map((a) => (
                <Link key={a.agent.id} to={`/agents/connect?project=${slug}&agent=${a.agent.id}`} className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm hover:bg-subtle">
                  <AgentIcon size={22} />
                  <span className="font-medium">{a.agent.name}</span>
                  <span className="text-xs text-muted">Connect</span>
                </Link>
              ))}
            </div>
          </div>
        )}
      </section>

      {canMakeToken && <ProjectTokensSection slug={slug} onNewToken={() => setTokenFor("personal")} />}

      {loggedIn && (
        <section className="mt-8" aria-label="Rules for agents">
          <AgentRulesCard slug={slug} />
        </section>
      )}
      <NewTokenModal
        open={tokenFor !== null}
        agent={tokenFor === "personal" ? null : tokenFor}
        agents={myAgents.data ?? []}
        project={slug}
        onClose={() => setTokenFor(null)}
        onCreated={(t) => {
          rememberToken(t);
          setRevealed(t);
        }}
      />
      <TokenRevealModal token={revealed} onClose={() => setRevealed(null)} connectTo={revealed?.agent ? `/agents/connect?project=${slug}&agent=${revealed.agent.id}` : undefined} />
    </>
  );
}

/** A token works in this project when it is active and not limited to other projects. */
function worksIn(token: ApiToken, slug: string): boolean {
  return token.active && (!token.projects || token.projects.length === 0 || token.projects.includes(slug));
}

/** "Your tokens for this project": your personal tokens and your agents' tokens that work here. */
function ProjectTokensSection({ slug, onNewToken }: { slug: string; onNewToken: () => void }) {
  const tokens = useTokens(false);
  const [revoking, setRevoking] = useState<ApiToken | null>(null);
  const rows = (tokens.data ?? []).filter((t) => worksIn(t, slug));

  const columns: Column<ApiToken>[] = [
    {
      key: "name",
      header: "Token",
      render: (t) => (
        <div className="min-w-0">
          <div className="font-medium text-fg">{t.name}</div>
          <div className="text-xs text-muted">
            <TokenWho token={t} />
          </div>
          <div className="mt-1 md:hidden">
            <ScopeBadges scopes={t.scopes} />
          </div>
        </div>
      ),
    },
    { key: "scopes", header: "Access", hideOnMobile: true, render: (t) => <ScopeBadges scopes={t.scopes} /> },
    { key: "limits", header: "Where and until", hideOnMobile: true, render: (t) => <TokenLimits token={t} /> },
    {
      key: "last_used_at",
      header: "Last used",
      hideOnMobile: true,
      render: (t) => (t.last_used_at ? <TimeAgo date={t.last_used_at} /> : <span className="text-muted">never</span>),
    },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      className: "text-right",
      render: (t) => (
        <Button size="sm" variant="ghost" className="text-danger" onClick={() => setRevoking(t)} aria-label={`Revoke ${t.name}`}>
          Revoke
        </Button>
      ),
    },
  ];

  return (
    <section className="mt-8" aria-label="Your tokens for this project">
      <Card
        flush
        title="Your tokens for this project"
        actions={
          <>
            <Link to="/agents" className="hidden text-xs text-muted hover:text-accent sm:inline">
              All projects
            </Link>
            <Button size="sm" icon={<Plus size={14} />} onClick={onNewToken}>
              New token
            </Button>
          </>
        }
      >
        <p className="border-b border-line px-4 py-2.5 text-xs text-muted">
          Tokens that work here: your personal tokens (they act as you, for the cairn CLI and scripts) and your agents’ tokens (they act for you). A token for all projects shows here too; revoking it stops it everywhere.
        </p>
        {tokens.isLoading && <PageSpinner />}
        <ErrorBox error={tokens.error} className="m-4" />
        {tokens.data && (
          <Table
            columns={columns}
            rows={rows}
            rowKey={(t) => t.id}
            empty={<p className="px-4 py-8 text-center text-sm text-muted">No token works here yet. Connect your agent, or make a personal token.</p>}
          />
        )}
        <p className="border-t border-line px-4 py-2.5 text-xs sm:hidden">
          <Link to="/agents" className="text-accent hover:underline">
            {ACCOUNT_TITLE}
          </Link>
        </p>
      </Card>
      <RevokeTokenModal token={revoking} onClose={() => setRevoking(null)} />
    </section>
  );
}

function ProjectAgentCard({ slug, row }: { slug: string; row: ProjectAgent }) {
  const [open, setOpen] = useState(false);
  return (
    <Card className="min-w-0">
      <div className="flex items-start gap-3">
        <AgentIcon />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-fg">{row.agent.name}</span>
            <span className="text-sm text-muted">for {row.owner.name}</span>
            <KindBadge kind={row.agent.kind} />
            {row.is_mine && <Badge tone="accent">Yours</Badge>}
          </div>
          {row.last_summary && <p className="mt-1 truncate text-sm text-fg" title={row.last_summary}>{row.last_summary}</p>}
          <p className="mt-1 text-xs text-muted">
            {row.event_count} {row.event_count === 1 ? "action" : "actions"} · last active <TimeAgo date={row.last_active_at} />
          </p>
        </div>
      </div>
      <div className="mt-3 border-t border-line pt-2">
        <button type="button" onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg" aria-expanded={open}>
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          <Activity size={13} aria-hidden /> What it did here
        </button>
        {open && <ProjectAgentEvents slug={slug} agentId={row.agent.id} />}
      </div>
    </Card>
  );
}

function ProjectAgentEvents({ slug, agentId }: { slug: string; agentId: string }) {
  const { data, isLoading, error } = useEvents(slug, { actor: agentId, limit: 15 });
  if (isLoading) return <Spinner className="mt-2" label="Loading…" />;
  if (error) return <ErrorBox error={error} className="mt-2" />;
  if (!data || data.items.length === 0) return <p className="mt-2 text-sm text-muted">Nothing yet.</p>;
  return (
    <ul className="mt-2 space-y-1.5">
      {data.items.map((e) => (
        <li key={e.id} className="flex min-w-0 items-baseline gap-2 text-sm">
          <code className="hidden shrink-0 font-mono text-xs text-muted sm:inline">{e.kind}</code>
          <span className="min-w-0 flex-1 truncate" title={e.summary}>
            {e.summary}
          </span>
          <TimeAgo date={e.ts} className="shrink-0 text-xs text-muted" />
        </li>
      ))}
      {data.total > data.items.length && (
        <li className="pt-1 text-xs">
          <Link to={`/p/${slug}/timeline`} className="text-accent hover:underline">
            See all {data.total} in the timeline
          </Link>
        </li>
      )}
    </ul>
  );
}
