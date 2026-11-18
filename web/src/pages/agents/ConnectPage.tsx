import { Eye, KeyRound, LogIn, PencilLine, Plus } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { useParams, useSearchParams } from "react-router";
import {
  AGENT_KIND_LABELS,
  AGENT_KINDS,
  agentInstructions,
  claudeCodeCommand,
  codexConfig,
  codexEnv,
  cursorConfig,
  genericMcpJson,
  mcpUrlFromBrowser,
  TOKEN_PLACEHOLDER,
  useAgents,
  useConnectInfo,
  useCreateAgent,
  useCreateToken,
  type Agent,
  type AgentKind,
  type ApiTokenCreated,
} from "@/api/agents";
import { useMe, useProjects } from "@/api/core";
import { Badge, Button, ButtonLink, Card, EmptyState, ErrorBox, Input, PageHeader, PageSpinner, Select, Tabs, type Crumb } from "@/components";
import { CodeBlock, rememberToken, StepSection, TokenRevealModal, useLastToken } from "./shared";

type ClientTab = "claude" | "codex" | "cursor" | "other";

const TAB_FOR_KIND: Record<string, ClientTab> = { "claude-code": "claude", codex: "codex", cursor: "cursor", custom: "other" };

/** /agents/connect and /p/:slug/agents/connect: copy-paste setup for Claude Code, Codex, Cursor and any MCP client. */
export default function ConnectPage() {
  const { slug } = useParams();
  const me = useMe();
  const loggedIn = !!me.data?.user;
  const crumbs: Crumb[] = slug ? [{ label: "Agents", to: `/p/${slug}/agents` }, { label: "Connect" }] : [{ label: "My agents", to: "/agents" }, { label: "Connect" }];

  if (me.isLoading) return <PageSpinner />;
  return (
    <>
      <PageHeader
        title="Connect your agent"
        breadcrumbs={crumbs}
        description="Give your AI agent (Claude Code, Codex, Cursor or any MCP client) access to Cairn. It then works in your projects for you, and everything it does shows in the log as “agent (for you)”."
      />
      {loggedIn ? (
        <ConnectSteps slug={slug ?? null} />
      ) : (
        <EmptyState icon={<KeyRound />} title="Log in to connect an agent" action={<ButtonLink to="/login" variant="primary" icon={<LogIn size={16} />}>Log in</ButtonLink>}>
          Each agent gets its own token, made from your account.
        </EmptyState>
      )}
      <ToolsCard />
    </>
  );
}

function ConnectSteps({ slug }: { slug: string | null }) {
  const [params, setParams] = useSearchParams();
  const agents = useAgents();
  const lastToken = useLastToken();
  const [revealed, setRevealed] = useState<ApiTokenCreated | null>(null);
  const agentId = params.get("agent") ?? "";
  const list = useMemo(() => agents.data ?? [], [agents.data]);
  const agent: Agent | undefined = list.find((a) => a.id === agentId);

  // Pick the first agent when none is chosen yet.
  useEffect(() => {
    if (!agentId && list.length > 0) {
      const next = new URLSearchParams(params);
      next.set("agent", list[0].id);
      setParams(next, { replace: true });
    }
  }, [agentId, list, params, setParams]);

  const token = lastToken && lastToken.agent?.id === agent?.id ? lastToken.token : null;
  const [tab, setTab] = useState<ClientTab>("claude");
  const agentKind = agent?.kind;
  useEffect(() => {
    if (agentKind) setTab(TAB_FOR_KIND[agentKind] ?? "other");
  }, [agentKind, agent?.id]);

  const chooseAgent = (id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set("agent", id);
    else next.delete("agent");
    setParams(next, { replace: true });
  };
  const onToken = (t: ApiTokenCreated | null) => {
    if (!t) return;
    rememberToken(t);
    setRevealed(t);
    if (t.agent) chooseAgent(t.agent.id);
  };

  return (
    <div className="space-y-8">
      <StepSection n={1} title="Choose the agent and get a token" description="Use one agent for each tool or machine, so the log shows which one did what.">
        {agents.isLoading && <PageSpinner />}
        <ErrorBox error={agents.error} />
        {agents.data && list.length === 0 && <NewAgentInline onCreated={onToken} />}
        {list.length > 0 && (
          <Card className="min-w-0">
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
              <Select
                label="Agent"
                value={agent?.id ?? ""}
                onChange={(e) => chooseAgent(e.target.value)}
                options={list.map((a) => ({ value: a.id, label: `${a.name} (${AGENT_KIND_LABELS[a.kind] ?? a.kind})` }))}
              />
              {agent && <TokenButton agent={agent} hasToken={!!token} onCreated={onToken} />}
            </div>
            <div className="mt-3 text-sm">
              {token ? (
                <p className="text-ok">The new token is filled in below. It is shown only on this page, until you leave it.</p>
              ) : (
                <p className="text-muted">
                  The snippets below show <code className="font-mono text-xs">{TOKEN_PLACEHOLDER}</code>. Replace it with your token, or create a new token to fill it in.
                  {agent && agent.token_count > 0 && ` ${agent.name} already has ${agent.token_count} active ${agent.token_count === 1 ? "token" : "tokens"}.`}
                </p>
              )}
            </div>
            <details className="mt-3 text-sm">
              <summary className="cursor-pointer text-muted hover:text-fg">Add another agent</summary>
              <div className="mt-3">
                <NewAgentInline onCreated={onToken} />
              </div>
            </details>
          </Card>
        )}
      </StepSection>

      <StepSection n={2} title="Add Cairn to your agent" description="Run this once on the machine where the agent works.">
        <Tabs
          value={tab}
          onChange={(id) => setTab(id as ClientTab)}
          tabs={[
            { id: "claude", label: "Claude Code" },
            { id: "codex", label: "Codex" },
            { id: "cursor", label: "Cursor" },
            { id: "other", label: "Other MCP client" },
          ]}
        />
        <ClientSnippets tab={tab} token={token ?? TOKEN_PLACEHOLDER} />
      </StepSection>

      <StepSection
        n={3}
        title="Tell your agent how to work"
        description="Put this in CLAUDE.md (Claude Code) or AGENTS.md (Codex and others) at the top of your code repo, so the agent logs its work without being asked."
      >
        <InstructionsSnippet slug={slug} />
      </StepSection>

      <StepSection n={4} title="Check that it works" description="Start a new session of your agent and ask:">
        <CodeBlock code="Use the cairn whoami tool, then list my Cairn projects." title="Ask your agent" />
        <p className="text-sm text-muted">
          It should answer with <span className="font-medium text-fg">{agent ? `${agent.name} (for …)` : "your agent’s name (for you)"}</span> and your projects. In Claude Code you can also type{" "}
          <code className="font-mono text-xs">/mcp</code> to see the connection. Cairn also offers a <code className="font-mono text-xs">log-my-work</code> prompt and a{" "}
          <code className="font-mono text-xs">cairn://guide</code> resource.
        </p>
      </StepSection>

      <TokenRevealModal token={revealed} onClose={() => setRevealed(null)} />
    </div>
  );
}

function TokenButton({ agent, hasToken, onCreated }: { agent: Agent; hasToken: boolean; onCreated: (t: ApiTokenCreated) => void }) {
  const create = useCreateToken();
  return (
    <div className="flex flex-col gap-1">
      <Button
        variant={hasToken ? "secondary" : "primary"}
        icon={<KeyRound size={16} />}
        loading={create.isPending}
        onClick={() => create.mutate({ name: `${agent.name} token`, agent_id: agent.id, scopes: ["read", "write"] }, { onSuccess: onCreated })}
      >
        {hasToken ? "Create another token" : "Create a token"}
      </Button>
      {create.error ? <ErrorBox error={create.error} /> : null}
    </div>
  );
}

function NewAgentInline({ onCreated }: { onCreated: (t: ApiTokenCreated | null) => void }) {
  const [name, setName] = useState("claude-code");
  const [kind, setKind] = useState<AgentKind>("claude-code");
  const create = useCreateAgent();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ name: name.trim(), kind, create_token: true }, { onSuccess: (r) => onCreated(r.token) });
  };
  return (
    <form onSubmit={submit} className="grid gap-3 rounded-lg border border-dashed border-line p-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
      <Select
        label="Kind"
        value={kind}
        onChange={(e) => {
          const k = e.target.value as AgentKind;
          setKind(k);
          if ((AGENT_KINDS as readonly string[]).includes(name) || !name.trim()) setName(k === "custom" ? "my-agent" : k);
        }}
        options={AGENT_KINDS.map((k) => ({ value: k, label: AGENT_KIND_LABELS[k] }))}
      />
      <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />
      <Button type="submit" variant="primary" icon={<Plus size={16} />} loading={create.isPending} disabled={!name.trim()}>
        Create agent and token
      </Button>
      {create.error ? <ErrorBox error={create.error} className="sm:col-span-3" /> : null}
    </form>
  );
}

function ClientSnippets({ tab, token }: { tab: ClientTab; token: string }) {
  const url = mcpUrlFromBrowser();
  if (tab === "claude")
    return (
      <div className="space-y-3">
        <CodeBlock title="Terminal" code={claudeCodeCommand(url, token)} />
        <p className="text-sm text-muted">
          This adds Cairn for you on this machine. Add <code className="font-mono text-xs">--scope project</code> to share it with a repo through{" "}
          <code className="font-mono text-xs">.mcp.json</code> — but then do not commit the token: use an environment variable instead.
        </p>
      </div>
    );
  if (tab === "codex")
    return (
      <div className="space-y-3">
        <CodeBlock title="~/.codex/config.toml" code={codexConfig(url)} />
        <CodeBlock title="Shell" code={codexEnv(token)} />
        <p className="text-sm text-muted">Codex reads the token from the CAIRN_TOKEN environment variable. You need a recent Codex version with HTTP MCP servers.</p>
      </div>
    );
  if (tab === "cursor")
    return (
      <div className="space-y-3">
        <CodeBlock title="~/.cursor/mcp.json" code={cursorConfig(url, token)} />
        <p className="text-sm text-muted">Or open Cursor settings → MCP → Add a new server, and paste the same URL and header.</p>
      </div>
    );
  return (
    <div className="space-y-3">
      <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
        <dt className="text-muted">Transport</dt>
        <dd>Streamable HTTP</dd>
        <dt className="text-muted">URL</dt>
        <dd className="break-all font-mono text-xs">{url}</dd>
        <dt className="text-muted">Header</dt>
        <dd className="break-all font-mono text-xs">Authorization: Bearer {token}</dd>
      </dl>
      <CodeBlock title="MCP config (JSON)" code={genericMcpJson(url, token)} />
    </div>
  );
}

function InstructionsSnippet({ slug }: { slug: string | null }) {
  const projects = useProjects("mine");
  const [picked, setPicked] = useState("");
  const project = slug ?? (picked || null);
  return (
    <div className="space-y-3">
      {!slug && projects.data && projects.data.items.length > 0 && (
        <Select
          label="Project"
          value={picked}
          onChange={(e) => setPicked(e.target.value)}
          placeholder="Choose a project"
          options={projects.data.items.map((p) => ({ value: p.slug, label: p.name }))}
          wrapperClassName="max-w-sm"
        />
      )}
      <CodeBlock title="CLAUDE.md or AGENTS.md" code={agentInstructions(project)} />
    </div>
  );
}

function ToolsCard() {
  const info = useConnectInfo();
  const [showAll, setShowAll] = useState(false);
  const tools = info.data?.tools.filter((t) => t.name !== "ping") ?? [];
  const writes = tools.filter((t) => !t.read_only);
  const reads = tools.filter((t) => t.read_only);
  const shown = (list: typeof tools) => (showAll ? list : list.slice(0, 8));
  return (
    <Card
      className="mt-10 min-w-0"
      title="What your agent can do"
      actions={info.data ? <Badge tone="neutral">{tools.length} tools</Badge> : undefined}
    >
      {info.isLoading && <PageSpinner />}
      <ErrorBox error={info.error} />
      {info.data && (
        <>
          <p className="mb-4 text-sm text-muted">
            Every tool checks the project role of the person the agent acts for. A read-only token can use only the “look” tools. Every change is recorded in the project log.
          </p>
          <div className="grid gap-6 md:grid-cols-2">
            <ToolList icon={<PencilLine size={14} />} title="Change things" tools={shown(writes)} />
            <ToolList icon={<Eye size={14} />} title="Look" tools={shown(reads)} />
          </div>
          {tools.length > 16 && (
            <Button size="sm" variant="ghost" className="mt-3" onClick={() => setShowAll((s) => !s)}>
              {showAll ? "Show fewer" : `Show all ${tools.length} tools`}
            </Button>
          )}
        </>
      )}
    </Card>
  );
}

function ToolList({ icon, title, tools }: { icon: ReactNode; title: string; tools: { name: string; title: string; description: string }[] }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted">
        {icon}
        {title}
      </h3>
      <ul className="space-y-2">
        {tools.map((t) => (
          <li key={t.name} className="min-w-0 text-sm">
            <code className="font-mono text-xs font-medium text-accent">{t.name}</code>
            <p className="text-muted">{t.description}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

