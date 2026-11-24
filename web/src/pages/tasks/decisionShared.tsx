/** Shared pieces of the decisions pages (module D). */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { DECISION_STATUSES, useCreateDecision, type DecisionInput, type DecisionStatus } from "@/api/tasks";
import { Button, ErrorBox, Input, MentionTextarea, Modal, Select } from "@/components";
import { MoreDetails } from "@/pages/data/MoreDetails";

export const decisionStatusOptions = DECISION_STATUSES.filter((s) => s !== "superseded").map((s) => ({ value: s, label: s[0].toUpperCase() + s.slice(1) }));

export const DECISION_STATUS_HELP: Record<DecisionStatus, string> = {
  proposed: "Suggested, not agreed yet.",
  accepted: "Agreed. The team works this way.",
  superseded: "Replaced by a newer decision.",
  rejected: "Considered and not taken.",
};

/** Modal to record a decision. With `supersedes`, the new decision replaces that older one. */
export function NewDecisionModal({
  open,
  onClose,
  projectSlug,
  supersedes,
  initial,
}: {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  supersedes?: { number: number; title: string };
  initial?: Partial<DecisionInput>;
}) {
  const create = useCreateDecision(projectSlug);
  const navigate = useNavigate();
  const blank = { title: "", context: "", decision: "", alternatives: "", status: "proposed" as DecisionStatus, decided_on: "" };
  const [f, setF] = useState(blank);
  useEffect(() => {
    if (open) setF({ ...blank, ...initial, decided_on: initial?.decided_on ?? "", status: initial?.status ?? (supersedes ? "accepted" : "proposed") } as typeof blank);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const set = (patch: Partial<typeof blank>) => setF((p) => ({ ...p, ...patch }));
  const close = () => {
    create.reset();
    onClose();
  };
  const submit = () => {
    if (!f.title.trim()) return;
    create.mutate(
      {
        title: f.title.trim(),
        context: f.context,
        decision: f.decision,
        alternatives: f.alternatives,
        status: f.status,
        decided_on: f.decided_on || null,
        supersedes: supersedes ? String(supersedes.number) : null,
        source_meeting_id: initial?.source_meeting_id ?? null,
      },
      {
        onSuccess: (d) => {
          close();
          navigate(`/p/${projectSlug}/decisions/${d.number}`);
        },
      },
    );
  };
  return (
    <Modal
      open={open}
      onClose={close}
      size="lg"
      title={supersedes ? `Replace D${supersedes.number} with a new decision` : "Record a decision"}
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={create.isPending} disabled={!f.title.trim()}>
            {supersedes ? "Record and replace" : "Record decision"}
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        }}
      >
        {supersedes && (
          <p className="rounded-md bg-subtle px-3 py-2 text-sm text-muted">
            D{supersedes.number} “{supersedes.title}” will be marked as <strong className="text-fg">superseded</strong> and will point to this new decision.
          </p>
        )}
        <Input label="Title" value={f.title} onChange={(e) => set({ title: e.target.value })} placeholder="e.g. Use a 1 km grid for all inputs" autoFocus />
        <MentionTextarea projectSlug={projectSlug} label="Context" hint="Why do we need to decide? What is the situation?" rows={3} value={f.context} onChange={(e) => set({ context: e.target.value })} />
        <MentionTextarea projectSlug={projectSlug} label="Decision" hint="What we will do." rows={3} value={f.decision} onChange={(e) => set({ decision: e.target.value })} />
        <MoreDetails count={[!!f.alternatives.trim(), !!f.decided_on].filter(Boolean).length}>
          <MentionTextarea projectSlug={projectSlug} label="Alternatives" hint="Other options we looked at, and why we did not take them." rows={3} value={f.alternatives} onChange={(e) => set({ alternatives: e.target.value })} />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Select label="Status" value={f.status} onChange={(e) => set({ status: e.target.value as DecisionStatus })} options={decisionStatusOptions} hint={DECISION_STATUS_HELP[f.status]} />
            <Input label="Decided on" type="date" value={f.decided_on} onChange={(e) => set({ decided_on: e.target.value })} hint="Empty = today when accepted." />
          </div>
        </MoreDetails>
        {create.error && <ErrorBox error={errorMessage(create.error)} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}
