/**
 * Follow / unfollow an item, as one "…" menu item of the item page (EntityPageShell).
 * API: GET/POST /api/projects/{slug}/follows. Followers get a notification in their inbox when
 * something happens on the item. (Creators, assignees and commenters are told anyway.)
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, BellOff } from "lucide-react";
import { api } from "@/api/client";
import { qk, useMe, type FollowState } from "@/api/core";
import type { MenuItem } from "./Menu";

/** "Follow (get notifications)" / "Stop following". Null while loading or for visitors who are not logged in. */
export function useFollowAction({ projectSlug, targetType, targetId }: { projectSlug: string; targetType?: string; targetId?: string }): MenuItem | null {
  const { data, me, toggle } = useFollowState(projectSlug, targetType, targetId);
  if (!me?.user || !data) return null;
  return data.following
    ? { label: "Stop following", icon: <BellOff size={14} aria-hidden />, onClick: () => toggle.mutate() }
    : { label: "Follow (get notifications)", icon: <Bell size={14} aria-hidden />, onClick: () => toggle.mutate() };
}

function useFollowState(projectSlug: string, targetType?: string, targetId?: string) {
  const qc = useQueryClient();
  const { data: me } = useMe();
  const key = qk.follow(projectSlug, targetType, targetId);
  const whole = !targetType;
  const params = whole ? undefined : { target_type: targetType, target_id: targetId };
  const { data } = useQuery({
    queryKey: key,
    queryFn: () => api.get<FollowState>(`/projects/${projectSlug}/follows`, params),
    enabled: !!projectSlug && (whole || !!targetId),
    retry: false,
  });
  const toggle = useMutation({
    mutationFn: () => api.post<FollowState>(`/projects/${projectSlug}/follows`, whole ? {} : { target_type: targetType, target_id: targetId }),
    onMutate: async () => {
      await qc.cancelQueries({ queryKey: key });
      const prev = qc.getQueryData<FollowState>(key);
      if (prev) qc.setQueryData(key, { following: !prev.following, followers: prev.followers + (prev.following ? -1 : 1) });
      return { prev };
    },
    onError: (_e, _v, ctx) => ctx?.prev && qc.setQueryData(key, ctx.prev),
    onSuccess: (fresh) => qc.setQueryData(key, fresh),
  });
  return { data, me, toggle };
}
