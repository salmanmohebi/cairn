/**
 * Follow / unfollow an entity, or the whole project when no target is given (module J owns this file).
 * Props: { projectSlug, targetType?, targetId? }. API: GET/POST /api/projects/{slug}/follows.
 * Followers get a notification in their inbox when something happens on the target.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, BellOff } from "lucide-react";
import { api, errorMessage } from "@/api/client";
import { qk, useMe, type FollowState } from "@/api/core";
import { Button } from "./Button";

export type FollowButtonProps = { projectSlug: string; targetType?: string; targetId?: string; className?: string; size?: "sm" | "md" };

export function FollowButton({ projectSlug, targetType, targetId, className, size = "sm" }: FollowButtonProps) {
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

  if (!me?.user || !data) return null;
  const what = whole ? "this project" : "this";
  const label = data.following ? "Following" : "Follow";
  return (
    <Button
      size={size}
      variant={data.following ? "secondary" : "ghost"}
      className={className}
      onClick={() => toggle.mutate()}
      disabled={toggle.isPending}
      aria-pressed={data.following}
      icon={data.following ? <BellOff size={14} aria-hidden /> : <Bell size={14} aria-hidden />}
      title={
        toggle.isError
          ? errorMessage(toggle.error)
          : data.following
            ? `You get notifications about ${what}. Click to stop.`
            : `Get notifications about ${what}`
      }
    >
      {label}
      {data.followers > 0 && <span className="rounded-full bg-subtle px-1.5 text-[11px] tabular-nums text-muted">{data.followers}</span>}
    </Button>
  );
}
