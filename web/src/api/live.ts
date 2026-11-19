/**
 * Live updates for an open project page.
 *
 * `useProjectLive(slug)` is mounted once by the project layout. It opens one Server-Sent Events
 * connection (GET /activity/stream) for the whole tab, and on each new project event it:
 *  - refreshes the queries that show that kind of thing (discussions, comments, steps, ...), and
 *  - bumps a per-project "tick" that pages can watch (the Home feed uses it to show "N new").
 * When the stream is not available, it falls back to a slow poll so pages still update.
 *
 * Steps and runs (PLAN A14): an agent can log many in a burst, so their refresh waits 2 s
 * (LOG_FLUSH_MS). A list page that shows "N new — show" (`useNewLogItems(slug, "steps")`) is not
 * refetched when new rows arrive: it counts them, and the reader loads them with show().
 * Lists that do not use the hook keep refreshing by themselves.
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
/** Steps and runs come in bursts from agents: refresh them at most every 2 s. */
export const LOG_FLUSH_MS = 2000;
const LOG_TYPES = new Set(["step", "run", "finding"]);

// ---------------------------------------------------------------- "N new" for Steps / Runs

export type NewItemsList = "steps" | "runs";
/** event kinds that add a row to the list */
const NEW_KINDS: Record<NewItemsList, string[]> = {
  steps: ["step.logged", "step.started", "step.created"],
  runs: ["run.registered", "run.created"],
};
const held = new Map<string, number>(); // `${slug}:${list}` -> new rows not shown yet
const holders = new Map<string, number>(); // `${slug}:${list}` -> mounted pages with a banner
const heldSubs = new Set<() => void>();
const heldKey = (slug: string, list: NewItemsList) => `${slug}:${list}`;
function notifyHeld() {
  heldSubs.forEach((f) => f());
}

/**
 * For a Steps or Runs list: `count` new rows arrived since the list was loaded; `show()` loads
 * them (refetches the list). While a page uses this hook, new rows do not refetch the list.
 */
export function useNewLogItems(slug: string, list: NewItemsList): { count: number; show: () => void } {
  const qc = useQueryClient();
  const k = heldKey(slug, list);
  useEffect(() => {
    holders.set(k, (holders.get(k) ?? 0) + 1);
    return () => {
      const n = (holders.get(k) ?? 1) - 1;
      if (n <= 0) {
        holders.delete(k);
        held.delete(k);
      } else holders.set(k, n);
    };
  }, [k]);
  const count = useSyncExternalStore(
    (f) => {
      heldSubs.add(f);
      return () => {
        heldSubs.delete(f);
      };
    },
    () => held.get(k) ?? 0,
    () => 0,
  );
  const show = () => {
    held.delete(k);
    notifyHeld();
    void qc.invalidateQueries({ queryKey: ["project", slug, "log", list] });
  };
  return { count, show };
}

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

function keysFor(slug: string, entityType: string, kinds: Set<string> = new Set()): QueryKey[] {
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
    case "finding": {
      const keys: QueryKey[] = [
        [...p, "log", "results"],
        [...p, "log", "timeline"],
        [...p, "log", "lifecycle"],
      ];
      for (const list of ["steps", "runs"] as const) {
        // a list with a "N new" banner is not refetched for new rows (only for changes)
        const hasBanner = (holders.get(heldKey(slug, list)) ?? 0) > 0;
        const onlyNew = kinds.size > 0 && [...kinds].every((k) => NEW_KINDS[list].includes(k) || !k.startsWith(list === "steps" ? "step." : "run."));
        if (!hasBanner || !onlyNew) keys.push([...p, "log", list]);
      }
      return keys;
    }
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
    let logTimer: number | undefined;
    // entity type -> event kinds seen since the last flush
    const pending = new Map<string, Set<string>>();
    const pendingLog = new Map<string, Set<string>>();

    const run = (from: Map<string, Set<string>>) => {
      const keys = new Map<string, QueryKey>();
      for (const [type, kinds] of from) {
        for (const k of keysFor(slug, type, kinds)) keys.set(JSON.stringify(k), k);
        // count new rows for the lists that show "N new"
        for (const list of ["steps", "runs"] as const) {
          const hk = heldKey(slug, list);
          if ((holders.get(hk) ?? 0) === 0) continue;
          const n = [...kinds].filter((k) => NEW_KINDS[list].includes(k)).length;
          if (n > 0) held.set(hk, (held.get(hk) ?? 0) + n);
        }
      }
      from.clear();
      keys.set("overview", ["project", slug, "overview"]);
      keys.set("home", ["project", slug, "home-summary"]);
      keys.set("unread", ["notifications", "unread"]);
      for (const k of keys.values()) void qc.invalidateQueries({ queryKey: k });
      notifyHeld();
      bump(slug);
    };
    const flush = () => {
      flushTimer = undefined;
      run(pending);
    };
    const flushLog = () => {
      logTimer = undefined;
      run(pendingLog);
    };
    const note = (into: Map<string, Set<string>>, type: string, kind: string) => {
      const set = into.get(type) ?? new Set<string>();
      if (kind) set.add(kind);
      into.set(type, set);
    };
    const onEvent = (ev: LiveEvent) => {
      if (LOG_TYPES.has(ev.entity_type)) {
        note(pendingLog, ev.entity_type, ev.kind);
        if (logTimer === undefined) logTimer = window.setTimeout(flushLog, LOG_FLUSH_MS);
        return;
      }
      note(pending, ev.entity_type, ev.kind);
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
      note(pending, "thread", "");
      note(pending, "step", "");
      flush();
    }, POLL_MS);

    return () => {
      closed = true;
      window.clearTimeout(retryTimer);
      window.clearTimeout(flushTimer);
      window.clearTimeout(logTimer);
      window.clearInterval(poll);
      es?.close();
    };
  }, [slug, qc]);
}
