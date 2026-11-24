/** Shows the form of a new item when some part of the app calls openNewItem() (layout/newItem.ts). */
import { Suspense, lazy, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { useMe, useProject } from "@/api/core";
import { NEW_ITEM_EVENT, type NewItemKind } from "./newItem";

// the forms load only when first opened (they are not part of the app shell)
const NewIdeaModal = lazy(() => import("@/pages/ideas/shared").then((m) => ({ default: m.NewIdeaModal })));
const NewThreadModal = lazy(() => import("@/pages/talk/shared").then((m) => ({ default: m.NewThreadModal })));
const NewTaskModal = lazy(() => import("@/pages/tasks/shared").then((m) => ({ default: m.NewTaskModal })));
const NewMeetingModal = lazy(() => import("@/pages/docs/MeetingsPage").then((m) => ({ default: m.NewMeetingModal })));
const NewDecisionModal = lazy(() => import("@/pages/tasks/decisionShared").then((m) => ({ default: m.NewDecisionModal })));
const DatasetFormModal = lazy(() => import("@/pages/data/DatasetForm").then((m) => ({ default: m.DatasetFormModal })));
const IssueFormModal = lazy(() => import("@/pages/data/IssueForm").then((m) => ({ default: m.IssueFormModal })));
const ResultFormModal = lazy(() => import("@/pages/log/ResultForm").then((m) => ({ default: m.ResultFormModal })));
const NewDocModal = lazy(() => import("@/pages/docs/DocsPage").then((m) => ({ default: m.NewDocModal })));

export function NewItemHost({ slug }: { slug: string }) {
  const { data: project } = useProject(slug);
  const { data: me } = useMe();
  const canWrite = !!project?.can_write;
  // same rule as useTalkPerms (pages/talk/shared), without loading that module in the shell
  const canTalk = !!me?.user && !!project?.my_role && (me?.scopes ?? []).includes("write");
  const navigate = useNavigate();
  const [kind, setKind] = useState<NewItemKind | null>(null);
  // kept after closing, so the closing form does not unmount at once (no flash)
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onOpen = (e: Event) => {
      setKind((e as CustomEvent<NewItemKind>).detail);
      setOpen(true);
    };
    window.addEventListener(NEW_ITEM_EVENT, onOpen);
    return () => window.removeEventListener(NEW_ITEM_EVENT, onOpen);
  }, []);
  if (!kind) return null;
  if (kind === "question" ? !canTalk : !canWrite) return null;
  const close = () => setOpen(false);
  return (
    <Suspense fallback={null}>
      {kind === "idea" && <NewIdeaModal slug={slug} open={open} onClose={close} onCreated={(i) => navigate(`/p/${slug}/ideas/${i.number}`)} />}
      {kind === "question" && <NewThreadModal slug={slug} open={open} onClose={close} />}
      {kind === "task" && <NewTaskModal projectSlug={slug} open={open} onClose={close} onCreated={(t) => navigate(`/p/${slug}/tasks/${t.number}`)} />}
      {kind === "meeting" && <NewMeetingModal slug={slug} open={open} onClose={close} />}
      {kind === "decision" && <NewDecisionModal projectSlug={slug} open={open} onClose={close} />}
      {kind === "dataset" && <DatasetFormModal projectSlug={slug} open={open} onClose={close} />}
      {kind === "issue" && <IssueFormModal projectSlug={slug} open={open} onClose={close} />}
      {kind === "result" && <ResultFormModal projectSlug={slug} open={open} onClose={close} />}
      {kind === "doc" && <NewDocModal slug={slug} open={open} onClose={close} />}
    </Suspense>
  );
}
