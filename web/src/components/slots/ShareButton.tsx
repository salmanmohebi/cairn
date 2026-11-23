import { Eye, Link2, Plus, Share2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useProject } from "@/api/core";
import { useSharingSettings, useShares, type ShareCreated } from "@/api/sharing";
import { Button } from "../Button";
import type { MenuItem } from "../Menu";
import { Modal } from "../Modal";
import { TimeAgo } from "../TimeAgo";
import { CopyField, ItemsPicker, ShareForm, ShareStatusBadge } from "@/pages/sharing/parts";
import type { EntitySlotProps } from "./types";

// Entity types that can be shared one by one (SPEC-V2 L).
const SHAREABLE = new Set(["doc", "meeting", "finding", "idea", "board", "decision", "issue", "run", "dataset", "step", "task", "thread", "paper", "chapter", "submission", "repo", "file"]);

/**
 * Slot (module L): header action "Share" on entity pages. Makes a link that people without an
 * account can open (/s/<token>), with options (comments, expiry, password), and lists the links
 * that already show this item. Shown to people who may share (owners; editors if allowed).
 */
export function ShareButton({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const { data: project } = useProject(projectSlug);
  const canTry = !!project && (project.my_role === "owner" || project.my_role === "editor") && SHAREABLE.has(targetType);
  const { data: settings } = useSharingSettings(canTry ? projectSlug : undefined);
  const [open, setOpen] = useState(false);
  if (!canTry || !settings?.can_share) return null;
  return (
    <>
      <Button size="sm" icon={<Share2 size={14} />} onClick={() => setOpen(true)} title="Share with people outside the project">
        Share
      </Button>
      {open && <ShareModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * The same action as a "…" menu item (Cairn Lite). `item` is null when you cannot share here;
 * render `modal` somewhere.
 */
export function useShareAction({ projectSlug, targetType, targetId }: EntitySlotProps): { item: MenuItem | null; modal: ReactNode } {
  const { data: project } = useProject(projectSlug);
  const canTry = !!project && (project.my_role === "owner" || project.my_role === "editor") && SHAREABLE.has(targetType);
  const { data: settings } = useSharingSettings(canTry ? projectSlug : undefined);
  const [open, setOpen] = useState(false);
  if (!canTry || !settings?.can_share) return { item: null, modal: null };
  return {
    item: { label: "Share with a link…", icon: <Share2 size={14} aria-hidden />, onClick: () => setOpen(true) },
    modal: open ? <ShareModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} /> : null,
  };
}

function ShareModal({ projectSlug, targetType, targetId, onClose }: EntitySlotProps & { onClose: () => void }) {
  const [created, setCreated] = useState<ShareCreated | null>(null);
  const [adding, setAdding] = useState(false);
  const [more, setMore] = useState<string[]>([]);
  const self = `${targetType}:${targetId}`;
  const { data: existing } = useShares(projectSlug, { type: targetType, id: targetId });
  const active = (existing ?? []).filter((s) => s.status === "active");
  return (
    <Modal open onClose={onClose} title="Share with a link" size="md">
      {created ? (
        <div className="space-y-4">
          <CopyField
            value={created.url}
            label="Your link"
            hint="Copy it now: for safety it is shown only once. Anyone with the link can open it, also without an account."
          />
          <p className="text-sm text-muted">
            Links to other items in this one show as <span className="italic">private item</span>.
          </p>
          <div className="flex justify-between gap-2">
            <Link to={`/p/${projectSlug}/settings/sharing`} className="text-sm text-accent hover:underline">
              Manage share links
            </Link>
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-5">
          <p className="text-sm text-muted">
            People who open the link see only {more.length ? `this item and ${more.length === 1 ? "1 more" : `${more.length} more`}` : "this item"}, in a simple reading view. They cannot see the rest of the project.
          </p>
          <ShareForm
            slug={projectSlug}
            target={more.length ? { kind: "collection", refs: [self, ...more.filter((r) => r !== self)] } : { kind: "entity", refs: [self] }}
            onCreated={setCreated}
            extra={
              adding ? (
                <ItemsPicker slug={projectSlug} value={more} onChange={(refs) => setMore(refs.filter((r) => r !== self))} label="More items in the same link" hint="One link for several items, for example a doc with two results." />
              ) : (
                <button type="button" onClick={() => setAdding(true)} className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
                  <Plus size={14} aria-hidden /> Add more items to this link
                </button>
              )
            }
          />
          {active.length > 0 && (
            <div className="border-t border-line pt-4">
              <p className="mb-2 text-sm font-medium text-fg">Links that already show this</p>
              <ul className="space-y-2">
                {active.map((s) => (
                  <li key={s.id} className="flex flex-wrap items-center gap-2 text-sm">
                    <Link2 size={14} className="text-muted" />
                    <span className="min-w-0 flex-1 truncate text-fg">{s.title}</span>
                    <span className="inline-flex items-center gap-1 text-xs text-muted">
                      <Eye size={12} /> {s.views}
                    </span>
                    <span className="text-xs text-muted">
                      <TimeAgo date={s.created_at} />
                    </span>
                    <ShareStatusBadge status={s.status} />
                  </li>
                ))}
              </ul>
              <Link to={`/p/${projectSlug}/settings/sharing`} className="mt-2 inline-block text-xs text-accent hover:underline">
                Stop or change links
              </Link>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
