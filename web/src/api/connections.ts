/**
 * Connections of one item (the typed local graph around an item page, docs/DESIGN.md
 * "Connections"). The server walks the links from the focus and answers one question:
 *   up          "How we got here"       (result, decision, doc, submission, run)
 *   down        "What depends on this"  (dataset, pointer, issue, step, repo)
 *   for_against "For and against"       (idea, thread)
 *   nearby      "Nearby"                (everything else)
 *
 *   const { data } = useConnections(slug, "finding", id);          // the type's default mode
 *   const { data } = useConnections(slug, "finding", id, "down");  // another mode
 *   const stance = useSetStance(slug); stance.mutate({ id: linkId, stance: "opposes" });
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "./client";
import { useLiveTick } from "./live";

export type ConnMode = "up" | "down" | "for_against" | "nearby";
export type Family = "data" | "work" | "claim" | "think" | "problem" | "source" | "other";
export type Ring = "checked" | "draft" | "dead" | "suspect" | "none";
export type Side = "up" | "down" | "top" | "bottom" | "center";
export type Stance = "supports" | "opposes" | "informs";
export type EdgeStyle = "lineage" | "evidence" | "problem" | "loose";

export type ConnCluster = {
  count: number;
  rel: string;
  by_status: Record<string, number>;
  best: string | null;
  members: ConnNode[];
};

export type ConnNode = {
  /** "type:key" */
  ref: string;
  type: string;
  key: string;
  title: string;
  family: Family;
  status: string | null;
  ring: Ring;
  suspect_reason: string | null;
  url: string;
  distance: number;
  side: Side;
  cluster: ConnCluster | null;
  owner: string | null;
  updated_at: string | null;
};

export type ConnEdge = {
  /** the link id (needed to change the stance; may be missing on edges into a cluster) */
  id?: string | null;
  src: string;
  dst: string;
  rel: string;
  style: EdgeStyle;
  stance: Stance | null;
  stance_explicit: boolean;
  label: string;
  agent: { name: string; for_person: string | null } | null;
  confirmed: boolean;
};

export type Connections = {
  focus: ConnNode;
  mode: ConnMode;
  default_mode: ConnMode;
  modes: ConnMode[];
  nodes: ConnNode[];
  edges: ConnEdge[];
  truncated: number;
  health: string | null;
};

/** The words of each mode (the question it answers). */
export const MODE_LABEL: Record<ConnMode, string> = {
  up: "How we got here",
  down: "What depends on this",
  for_against: "For and against",
  nearby: "Nearby",
};

export const connKey = (slug: string, type: string, key: string, mode?: ConnMode, depth?: number) =>
  // under ["project", slug, "links"]: adding or removing a link refreshes it too
  ["project", slug, "links", "connections", type, key, mode ?? "", depth ?? 0] as const;

/** The connections of one item. Without `mode` the server picks the type's default. */
export function useConnections(slug: string, type: string, key: string, mode?: ConnMode, depth?: number, enabled = true) {
  const qc = useQueryClient();
  const tick = useLiveTick(slug);
  // live updates (a link added by an agent, a new issue): refresh in the background
  useEffect(() => {
    if (tick > 0) void qc.invalidateQueries({ queryKey: ["project", slug, "links", "connections"] });
  }, [qc, slug, tick]);
  return useQuery({
    queryKey: connKey(slug, type, key, mode, depth),
    queryFn: () => api.get<Connections>(`/projects/${slug}/connections/${encodeURIComponent(type)}/${encodeURIComponent(key)}`, { mode, depth }),
    enabled: enabled && !!slug && !!type && !!key,
    // keep the last picture while the next one loads: nothing jumps between loads
    placeholderData: keepPreviousData,
    staleTime: 15_000,
  });
}

/** Change the stance of an evidence link (editors). `null` goes back to the result's outcome. */
export function useSetStance(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, stance }: { id: string; stance: Stance | null }) => api.patch(`/projects/${slug}/links/${id}`, { stance }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
      // the idea page lists its evidence with the stance; badges on lists count stances
      void qc.invalidateQueries({ queryKey: ["project", slug, "ideas"] });
      void qc.invalidateQueries({ queryKey: ["project", slug, "for-against"] });
    },
  });
}

/** A person confirms a link an agent made (it stops being dashed). */
export function useConfirmLink(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id }: { id: string }) => api.patch(`/projects/${slug}/links/${id}`, { confirmed: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug, "links"] }),
  });
}
