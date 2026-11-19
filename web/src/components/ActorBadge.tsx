import clsx from "clsx";
import { Bot, FileText } from "lucide-react";
import type { ActorRef } from "@/api/core";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

/** Small round avatar with initials. Background lightness 0.50 keeps white initials at 4.5:1 or more (A13). */
export function Avatar({ name, size = 20, className }: { name: string; size?: number; className?: string }) {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const hue = hash % 360;
  return (
    <span
      aria-hidden
      className={clsx("inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white", className)}
      style={{ width: size, height: size, fontSize: size * 0.42, background: `oklch(0.50 0.09 ${hue})` }}
    >
      {initials(name)}
    </span>
  );
}

/** Items made by hand in the project folder (a file without `by:`) have no Cairn user. */
export const FILE_AUTHOR = "someone (in a file)";

export function actorName(actor: ActorRef | null | undefined): string {
  if (!actor || !actor.user) return actor?.agent ? actor.agent.name : FILE_AUTHOR;
  return actor.agent ? `${actor.agent.name} (for ${actor.user.name})` : actor.user.name;
}

/** "Sara" or "claude-code (for Sara)" with an avatar or a bot icon. */
export function ActorBadge({ actor, size = "md", showAvatar = true, className }: { actor: ActorRef | null | undefined; size?: "sm" | "md"; showAvatar?: boolean; className?: string }) {
  const userName = actor?.user?.name ?? (actor?.agent ? "someone" : FILE_AUTHOR);
  const fromFile = !actor?.user && !actor?.agent;
  const px = size === "sm" ? 16 : 20;
  return (
    <span className={clsx("inline-flex min-w-0 items-center gap-1.5", size === "sm" ? "text-xs" : "text-sm", className)} title={actorName(actor)}>
      {showAvatar &&
        (actor?.agent ? (
          <span className="inline-flex shrink-0 items-center justify-center rounded-full bg-violet-soft text-violet" style={{ width: px, height: px }}>
            <Bot size={px * 0.65} aria-hidden />
          </span>
        ) : fromFile ? (
          <span className="inline-flex shrink-0 items-center justify-center rounded-full bg-subtle text-muted" style={{ width: px, height: px }}>
            <FileText size={px * 0.6} aria-hidden />
          </span>
        ) : (
          <Avatar name={userName} size={px} />
        ))}
      <span className="truncate">
        {actor?.agent ? (
          <>
            <span className="font-medium text-fg">{actor.agent.name}</span> <span className="text-muted">(for {userName})</span>
          </>
        ) : (
          <span className="font-medium text-fg">{userName}</span>
        )}
      </span>
    </span>
  );
}
