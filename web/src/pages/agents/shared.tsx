import clsx from "clsx";
import { Bot, Check, Copy, KeyRound, TriangleAlert } from "lucide-react";
import { useState, useSyncExternalStore, type ReactNode } from "react";
import { AGENT_KIND_LABELS, type ApiTokenCreated } from "@/api/agents";
import { Badge, Button, ButtonLink, Modal } from "@/components";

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
      <pre className="overflow-x-auto px-3 py-2.5 text-[12.5px] leading-relaxed text-fg">
        <code className="font-mono whitespace-pre">{code}</code>
      </pre>
    </div>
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
  const write = scopes.includes("write");
  return write ? <Badge tone="accent">Read and write</Badge> : <Badge tone="neutral">Read only</Badge>;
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
