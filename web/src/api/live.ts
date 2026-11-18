/**
 * Live updates for an open project page.
 *
 * `useProjectLive(slug)` is mounted once by the project layout. It opens one Server-Sent Events
 * connection (GET /activity/stream) for the whole tab, and on each new project event it:
 *  - refreshes the queries that show that kind of thing (discussions, comments, steps, ...), and
 *  - bumps a per-project "tick" that pages can watch (the Home feed uses it to show "N new").
 * When the stream is not available, it falls back to a slow poll so pages still update.
 */
import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";
import { apiUrl } from "./client";
import type { CairnEvent } from "./core";

export type LiveEvent = Pick<CairnEvent, "seq" | "kind" | "entity_type" | "entity_id" | "actor">;

/** Fallback poll when the stream is down. */
const POLL_MS = 30_000;
/** Group bursts of events (an agent can log several things at once) into one refresh. */
const FLUSH_MS = 400;

// ---------------------------------------------------------------- tick store (per project)

const ticks = new Map<string, number>();
const subs = new Set<() => void>();

function bump(slug: string) {
  ticks.set(slug, (ticks.get(slug) ?? 0) + 1);
  subs.forEach((f) => f());
}

function subscribe(f: () => void) {
  subs.add(f);
  return () => {
    subs.delete(f);
  };
}

/**
 * A number that goes up each time something new happens in this project (0 = nothing yet).
 * Use it as an effect dependency to re-check data that is not refreshed by itself.
 */
export function useLiveTick(slug: string): number {
  return useSyncExternalStore(
    subscribe,
    () => ticks.get(slug) ?? 0,
    () => 0,
  );
}

// ---------------------------------------------------------------- which queries to refresh

function keysFor(slug: string, entityType: string): QueryKey[] {
  const p = ["project", slug] as const;
  switch (entityType) {
    case "thread":
    case "post":
      return [[...p, "threads"]];
    case "comment":
      return [[...p, "comments"], [...p, "threads"]];
    case "reaction":
      return [[...p, "reactions"]];
    case "step":
    case "run":
    case "finding":
      return [
        [...p, "log", "steps"],
        [...p, "log", "runs"],
        [...p, "log", "results"],
        [...p, "log", "timeline"],
        [...p, "log", "lifecycle"],
      ];
    case "idea":
      return [
        [...p, "ideas", "list"],
        [...p, "ideas", "stats"],
      ];
    default:
      return [[...p, "log", "timeline"]];
  }
}

// ---------------------------------------------------------------- the hook

/** Keep this project's open pages up to date. Mount once per project page tree. */
export function useProjectLive(slug: string | undefined) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!slug) return;
    let closed = false;
    let es: EventSource | null = null;
    let lastSeq: number | null = null;
    let live = false;
    let retryMs = 5000; // grows while the stream keeps failing (e.g. no access), up to 2 minutes
    let retryTimer: number | undefined;
    let flushTimer: number | undefined;
    const pending = new Set<string>();

    const flush = () => {
      flushTimer = undefined;
      const keys = new Map<string, QueryKey>();
      for (const type of pending) for (const k of keysFor(slug, type)) keys.set(JSON.stringify(k), k);
      pending.clear();
      keys.set("overview", ["project", slug, "overview"]);
      keys.set("unread", ["notifications", "unread"]);
      for (const k of keys.values()) void qc.invalidateQueries({ queryKey: k });
      bump(slug);
    };
    const onEvent = (ev: LiveEvent) => {
      pending.add(ev.entity_type);
      if (flushTimer === undefined) flushTimer = window.setTimeout(flush, FLUSH_MS);
    };

    const open = () => {
      if (closed || typeof EventSource === "undefined") return;
      // no after_seq the first time: the server starts "now"
      es = new EventSource(apiUrl(`/projects/${slug}/activity/stream`, lastSeq !== null ? { after_seq: lastSeq } : undefined), {
        withCredentials: true,
      });
      es.addEventListener("hello", (e) => {
        live = true;
        retryMs = 5000;
        try {
          const seq = JSON.parse((e as MessageEvent).data).last_seq;
          if (typeof seq === "number" && lastSeq === null) lastSeq = seq;
        } catch {
          /* ignore */
        }
      });
      es.addEventListener("event", (e) => {
        try {
          const item = JSON.parse((e as MessageEvent).data) as { event: LiveEvent };
          if (lastSeq !== null && item.event.seq <= lastSeq) return;
          lastSeq = item.event.seq;
          onEvent(item.event);
        } catch {
          /* ignore a bad message */
        }
      });
      es.addEventListener("bye", (e) => {
        let reason = "";
        try {
          reason = JSON.parse((e as MessageEvent).data).reason;
        } catch {
          /* ignore */
        }
        es?.close();
        live = false;
        if (reason !== "forbidden" && !closed) retryTimer = window.setTimeout(open, 500);
      });
      es.onerror = () => {
        live = false;
        if (!closed && es?.readyState === EventSource.CLOSED) {
          retryTimer = window.setTimeout(open, retryMs);
          retryMs = Math.min(retryMs * 2, 120_000);
        }
      };
    };
    open();

    // Fallback: when the stream is down (or not supported), check now and then.
    const poll = window.setInterval(() => {
      if (live || document.hidden) return;
      pending.add("thread");
      pending.add("step");
      flush();
    }, POLL_MS);

    return () => {
      closed = true;
      window.clearTimeout(retryTimer);
      window.clearTimeout(flushTimer);
      window.clearInterval(poll);
      es?.close();
    };
  }, [slug, qc]);
}
