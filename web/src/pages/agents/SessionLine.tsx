/**
 * "Part of the session claude-code (for Sara), Tue 24 Nov, 14:02–15:30 · not reviewed yet" on an
 * item page (D6). Renders nothing when no agent session made the item (a person in the web app).
 *
 *   <SessionLine projectSlug={slug} targetType="run" targetId={run.id} />
 */
import clsx from "clsx";
import { Link } from "react-router";
import { sessionWhen, useSessionFor } from "./sessions";

export function SessionLine({ projectSlug, targetType, targetId, className }: { projectSlug: string; targetType: string; targetId: string; className?: string }) {
  const q = useSessionFor(projectSlug, targetType, targetId);
  const s = q.data;
  if (!s) return null;
  return (
    <p className={clsx("text-meta text-muted", className)}>
      Part of the session{" "}
      <Link to={`/p/${projectSlug}/agents?session=${s.id}`} className="underline underline-offset-2 hover:text-accent">
        {s.who}, {sessionWhen(s)}
      </Link>
      {s.reviewed_at ? ` · reviewed by ${s.reviewed_by?.name ?? "someone"}` : " · not reviewed yet"}
    </p>
  );
}
