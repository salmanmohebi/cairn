/**
 * Presence: who has this document open now (heartbeat every 10 s, 20 s TTL on the server), and
 * a soft warning when someone else is editing it.
 */
import { Pencil } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Avatar, actorName } from "../ActorBadge";
import { leavePresence, sendPresence, type PresenceViewer } from "./api";

const BEAT_MS = 10_000;

function clientId(): string {
  try {
    const key = "cairn-presence-client";
    let id = sessionStorage.getItem(key);
    if (!id) {
      id = Math.random().toString(36).slice(2, 12);
      sessionStorage.setItem(key, id);
    }
    return id;
  } catch {
    return "default";
  }
}

/** Heartbeat while mounted (and the tab is visible). Returns the other people here. */
export function usePresence(slug: string, target: string | null, editing: boolean, enabled: boolean): PresenceViewer[] {
  const [viewers, setViewers] = useState<PresenceViewer[]>([]);
  const cid = useMemo(clientId, []);
  const editingRef = useRef(editing);
  editingRef.current = editing;

  useEffect(() => {
    if (!enabled || !target || !slug) return;
    let alive = true;
    let timer = 0;
    const beat = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") {
        timer = window.setTimeout(beat, BEAT_MS);
        return;
      }
      sendPresence(slug, target, editingRef.current, cid)
        .then((res) => alive && setViewers(res.viewers))
        .catch(() => undefined)
        .finally(() => {
          if (alive) timer = window.setTimeout(beat, BEAT_MS);
        });
    };
    beat();
    const onVis = () => document.visibilityState === "visible" && beat();
    document.addEventListener("visibilitychange", onVis);
    const onLeave = () => leavePresence(slug, target, cid);
    window.addEventListener("pagehide", onLeave);
    return () => {
      alive = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("pagehide", onLeave);
      onLeave();
    };
  }, [slug, target, enabled, cid]);

  // Tell others at once when editing starts or stops.
  useEffect(() => {
    if (!enabled || !target || !slug) return;
    sendPresence(slug, target, editing, cid)
      .then((res) => setViewers(res.viewers))
      .catch(() => undefined);
  }, [editing, enabled, target, slug, cid]);

  return viewers.filter((v) => !v.me);
}

export function PresenceAvatars({ viewers }: { viewers: PresenceViewer[] }) {
  if (!viewers.length) return null;
  const shown = viewers.slice(0, 4);
  const names = viewers.map((v) => actorName(v.actor) + (v.editing ? " (editing)" : "")).join(", ");
  return (
    <div className="docview-noprint flex items-center gap-1.5" role="group" title={`Here now: ${names}`} aria-label={`Here now: ${names}`}>
      <div className="flex -space-x-1.5">
        {shown.map((v) => (
          <span key={`${v.actor.user?.id}:${v.actor.agent?.id ?? ""}`} className="relative rounded-full ring-2 ring-surface">
            <Avatar name={v.actor.agent?.name ?? v.actor.user?.name ?? "?"} size={24} />
            {v.editing && (
              <span className="absolute -right-0.5 -bottom-0.5 inline-flex h-3 w-3 items-center justify-center rounded-full bg-warn text-white ring-1 ring-surface">
                <Pencil size={7} aria-hidden />
              </span>
            )}
          </span>
        ))}
      </div>
      {viewers.length > shown.length && <span className="text-xs text-muted">+{viewers.length - shown.length}</span>}
    </div>
  );
}

export function EditingWarning({ viewers, meEditing }: { viewers: PresenceViewer[]; meEditing: boolean }) {
  const editors = viewers.filter((v) => v.editing);
  if (!editors.length) return null;
  const names = editors.map((v) => actorName(v.actor));
  const who = names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  return (
    <div role="status" className="docview-noprint flex items-start gap-2 rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-sm text-warn">
      <Pencil size={15} className="mt-0.5 shrink-0" aria-hidden />
      <span>
        <strong className="font-semibold">{who}</strong> {names.length === 1 ? "is" : "are"} editing this page now.
        {meEditing ? " Your changes may clash. Save small steps and check the history." : " What you see may change soon."}
      </span>
    </div>
  );
}
