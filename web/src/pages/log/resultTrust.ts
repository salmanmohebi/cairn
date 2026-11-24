/**
 * Lane 2 trust on results: the extra fields of a result (outcome, the pinned check, the trust
 * chip), the check card and a PATCH that takes the new fields (outcome, check_items,
 * amend_reason). Rules live in cairn/trust.py and cairn/api/findings.py.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import type { RefInput, Result, ResultStatus } from "@/api/log";
import type { Trust } from "@/components/TrustChip";

export type Outcome = "positive" | "negative" | "inconclusive";

export const OUTCOMES: { value: Outcome; label: string; help: string }[] = [
  { value: "positive", label: "Worked", help: "The claim holds." },
  { value: "negative", label: "Did not work", help: "We tried it and it did not help. Worth keeping." },
  { value: "inconclusive", label: "Inconclusive", help: "The evidence does not decide it yet." },
];
export const OUTCOME_WORD: Record<Outcome, string> = { positive: "Worked", negative: "Did not work", inconclusive: "Inconclusive" };

/** A result with the trust fields (the server sends them on every result). */
export type TrustResult = Result & {
  outcome?: Outcome;
  check_items?: string[];
  checked_sha?: string | null;
  checked_commit?: string | null;
  trust?: Trust | null;
};

export type NumberCheck = { claim: string; verdict: "match" | "mismatch" | "not_found"; metric?: string | null; logged?: number | null; run?: string | null; run_title?: string | null; text: string };
export type FieldChange = { field: string; label: string; before: unknown; after: unknown };
export type SinceCheck = { pinned: boolean; changes: FieldChange[]; file?: string | null; commit?: string | null };
export type CheckItem = { key: string; label: string; hint: string };
export type PaperCheck = { ref: string; title: string; state: "found" | "not_found" | "confirmed"; text: string };
export type CheckCard = { trust: Trust; can_check: boolean; blocker?: string | null; numbers: NumberCheck[]; items: CheckItem[]; since_check?: SinceCheck | null; papers: PaperCheck[] };

/** Published and retracted results change only with a one-line reason ("Amend…"). */
export const LOCKED: ResultStatus[] = ["published", "retracted"];

export function useCheckCard(slug: string, id: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "log", "result", id, "check-card"],
    queryFn: () => api.get<CheckCard>(`/projects/${slug}/findings/${id}/check-card`),
    enabled: enabled && !!id,
  });
}

export type ResultPatch = {
  title?: string;
  body?: string;
  status?: ResultStatus;
  outcome?: Outcome;
  evidence?: RefInput[];
  check_note?: string;
  check_items?: string[];
  amend_reason?: string;
};

/** PATCH a result with the trust fields; refreshes everything that shows results. */
export function usePatchResult(slug: string, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ResultPatch) => api.patch<TrustResult>(`/projects/${slug}/findings/${id}`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["project", slug] });
    },
  });
}

/** Confirm a paper an agent added that the lookup did not find. */
export function useConfirmPaper(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (paperId: string) => api.post(`/projects/${slug}/papers/${paperId}/confirm`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug] }),
  });
}
