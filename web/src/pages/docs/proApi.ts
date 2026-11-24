/** Lane 4 (pro round) API calls of docs and meetings: meeting follow-ups (M8), live numbers in
 * docs (D5: freeze, check), and answers in comment threads (P9). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import { docKeys, type Doc, type ExtractedItem, type Meeting, type MeetingInput } from "@/api/docs";

// ---------------------------------------------------------------- meetings (M8)

export type MeetingRef = { id: string; title: string; date: string; url: string };
export type FollowUp = { previous: MeetingRef | null; attendees: string[]; notes: string; open_tasks: ExtractedItem[] };
/** A meeting answer with the follow-up fields. */
export type MeetingPro = Meeting & { follow_up_of_id?: string | null; follow_up_of?: MeetingRef | null; next_meeting?: MeetingRef | null };

/** The meeting a new one would follow up: `of` (an id) or, without it, the newest one with `title`. */
export function useFollowUp(slug: string, params: { of?: string; title?: string }, enabled = true) {
  const p = { of: params.of || undefined, title: params.title?.trim() || undefined };
  return useQuery({
    queryKey: ["project", slug, "meetings", "follow-up", p],
    queryFn: ({ signal }) => api.get<FollowUp>(`/projects/${slug}/meetings/follow-up`, p, signal),
    enabled: enabled && !!slug && !!(p.of || p.title),
    staleTime: 10_000,
  });
}

export function useCreateMeetingPro(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: MeetingInput & { follow_up_of?: string | null }) => api.post<MeetingPro>(`/projects/${slug}/meetings`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.meetings(slug) }),
  });
}

// ---------------------------------------------------------------- live numbers (D5)

export type NumberCheck = { live: boolean; numbers: { value: string; line: number; text: string }[] };

export function useCheckNumbers(slug: string, docId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["project", slug, "docs", "check-numbers", docId],
    queryFn: () => api.get<NumberCheck>(`/projects/${slug}/docs/${docId}/check-numbers`),
    enabled: enabled && !!slug && !!docId,
    staleTime: 0,
  });
}

export function useFreezeNumbers(slug: string, docId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (baseVersion: number) => api.post<{ doc: Doc; frozen: number }>(`/projects/${slug}/docs/${docId}/freeze`, { base_version: baseVersion }),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.docs(slug) }),
  });
}
