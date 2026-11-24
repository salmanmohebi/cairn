/**
 * Checked results (PLAN C3, decision D5): a person other than the author checks a result and
 * writes a short note; agents and the author ask a teammate instead. Shown on the Result page.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, BadgeCheck, UserCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { useMe, useMembers } from "@/api/core";
import type { Result } from "@/api/log";
import { Button, ErrorBox, Modal, Textarea, TimeAgo, type MenuItem } from "@/components";

function useInvalidate(slug: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["project", slug] });
}

/** Why the signed-in person may not check this result, or null when they may. */
export function useCheckBlocker(result: Result): string | null {
  const { data: me } = useMe();
  if (!me?.user) return "Log in to check results.";
  if (me.agent) return "Agents cannot check results. Ask a teammate.";
  if (result.created_by.user?.id === me.user.id) return "You shared this result, so a teammate has to check it.";
  return null;
}

/**
 * Cairn Lite: the check actions as "…" menu items (with their dialogs), and one quiet line
 * ("Checked by Tom · 2 days ago" or "Needs a new check") instead of the boxes.
 */
export function useCheckActions(slug: string, result: Result | undefined, canWrite: boolean): { items: MenuItem[]; modals: React.ReactNode } {
  const { data: me } = useMe();
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  if (!result) return { items: [], modals: null };
  // the same rules as useCheckBlocker (a teammate who did not write it, not an agent)
  const blocker = !me?.user || me.agent || result.created_by.user?.id === me.user.id ? "blocked" : null;
  const checked = result.status === "checked" || !!result.checked_at;
  const items: MenuItem[] =
    canWrite && result.status !== "retracted"
      ? [
          ...(blocker === null ? [{ label: checked ? "Check again" : "Check this result", icon: <BadgeCheck size={14} />, onClick: () => setChecking(true) }] : []),
          { label: "Request a check", icon: <UserCheck size={14} />, onClick: () => setAsking(true) },
        ]
      : [];
  const modals = (
    <>
      <CheckModal slug={slug} result={result} open={checking} onClose={() => setChecking(false)} />
      <RequestCheckModal slug={slug} result={result} open={asking} onClose={() => setAsking(false)} />
    </>
  );
  return { items, modals };
}

export function LiteCheckLine({ result }: { result: Result }) {
  const checked = result.status === "checked" || !!result.checked_at;
  if (result.needs_recheck)
    return (
      <p role="note" className="flex flex-wrap items-center gap-1.5 text-sm text-muted">
        <AlertTriangle size={14} className="text-warn" aria-hidden />
        Needs a new check: an issue about its evidence was opened or fixed after it was checked.
      </p>
    );
  if (!checked || !result.checked_by) return null;
  return (
    <p className="flex flex-wrap items-center gap-1.5 text-sm text-muted">
      <BadgeCheck size={14} className="text-ok" aria-hidden />
      Checked by {result.checked_by.name}
      {result.checked_at && (
        <>
          {" "}
          · <TimeAgo date={result.checked_at} />
        </>
      )}
      {result.check_note && <span className="break-words text-fg">: {result.check_note}</span>}
    </p>
  );
}

/** "Checked by Tom · 2 days ago: reran unet-cloudmask", the re-check warning, and the buttons. */
export function CheckPanel({ slug, result, canWrite }: { slug: string; result: Result; canWrite: boolean }) {
  const blocker = useCheckBlocker(result);
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  const checked = result.status === "checked" || !!result.checked_at;
  const canCheck = canWrite && blocker === null && result.status !== "retracted";
  const buttons = canWrite && result.status !== "retracted" && (
    <div className="flex flex-wrap gap-2">
      {canCheck && (
        <Button size="sm" icon={<BadgeCheck size={14} />} onClick={() => setChecking(true)}>
          {checked ? "Check again" : "Check this result"}
        </Button>
      )}
      <Button size="sm" variant="ghost" icon={<UserCheck size={14} />} onClick={() => setAsking(true)}>
        Request a check
      </Button>
    </div>
  );
  return (
    <>
      {result.needs_recheck && (
        <div role="alert" className="flex flex-wrap items-start gap-3 rounded-lg border border-warn/40 bg-warn-soft px-4 py-3 text-sm">
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" />
          <div className="min-w-0 flex-1">
            <div className="font-medium text-warn">Needs a new check</div>
            <p className="text-fg">An issue about its evidence was opened or fixed after it was checked.</p>
          </div>
          {buttons}
        </div>
      )}
      {checked && result.checked_by ? (
        <div className="flex flex-wrap items-start gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-sm">
          <BadgeCheck size={16} className="mt-0.5 shrink-0 text-ok" aria-hidden />
          <p className="min-w-0 flex-1 text-fg">
            <span className="font-medium">Checked by {result.checked_by.name}</span>
            {result.checked_at && (
              <span className="text-muted">
                {" "}
                · <TimeAgo date={result.checked_at} />
              </span>
            )}
            {result.check_note && <span className="break-words">: {result.check_note}</span>}
          </p>
          {!result.needs_recheck && buttons}
        </div>
      ) : (
        !result.needs_recheck &&
        canWrite &&
        result.status !== "retracted" && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-dashed border-line px-4 py-2.5 text-sm">
            <span className="min-w-0 flex-1 text-muted">Not checked yet. A teammate who did not write it can check it.</span>
            {buttons}
          </div>
        )
      )}
      <CheckModal slug={slug} result={result} open={checking} onClose={() => setChecking(false)} />
      <RequestCheckModal slug={slug} result={result} open={asking} onClose={() => setAsking(false)} />
    </>
  );
}

export function CheckModal({ slug, result, open, onClose }: { slug: string; result: Result; open: boolean; onClose: () => void }) {
  const done = useInvalidate(slug);
  const [note, setNote] = useState("");
  const m = useMutation({
    mutationFn: (check_note: string) => api.patch<Result>(`/projects/${slug}/findings/${result.id}`, { status: "checked", check_note }),
    onSuccess: () => {
      done();
      onClose();
    },
  });
  useEffect(() => {
    if (open) {
      setNote("");
      m.reset();
    }
  }, [open]); // reset when opened
  const submit = () => note.trim() && m.mutate(note.trim());
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Check this result"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!note.trim()} onClick={submit}>
            Mark as checked
          </Button>
        </>
      }
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <p className="text-sm text-muted">Say in one line what you checked, so others know what the check covers.</p>
        <Textarea
          label="What did you check?"
          rows={3}
          value={note}
          maxLength={5000}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
          }}
          placeholder="Reran the eval with seed 2; numbers match within 0.01."
        />
        <ErrorBox error={m.error} />
      </form>
    </Modal>
  );
}

export function RequestCheckModal({ slug, result, open, onClose }: { slug: string; result: Result; open: boolean; onClose: () => void }) {
  const done = useInvalidate(slug);
  const { data: me } = useMe();
  const members = useMembers(slug);
  const [picked, setPicked] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(false);
  const m = useMutation({
    mutationFn: () => api.post<Result>(`/projects/${slug}/findings/${result.id}/request-check`, { user_ids: picked, note }),
    onSuccess: () => {
      done();
      setSent(true);
    },
  });
  useEffect(() => {
    if (open) {
      setPicked([]);
      setNote("");
      setSent(false);
      m.reset();
    }
  }, [open]); // reset when opened
  const authorId = result.created_by.user?.id;
  const people = (members.data ?? []).filter((x) => x.role !== "guest" && x.user.id !== authorId && (me?.agent || x.user.id !== me?.user?.id));
  const toggle = (id: string) => setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Request a check"
      footer={
        sent ? (
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" loading={m.isPending} disabled={picked.length === 0} onClick={() => m.mutate()}>
              Send request
            </Button>
          </>
        )
      }
    >
      {sent ? (
        <p className="text-sm text-fg">Sent. They get a notification and can check the result from this page.</p>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-muted">Pick who should check it. They get a notification.</p>
          {members.isLoading ? (
            <p className="text-sm text-muted">Loading members…</p>
          ) : people.length === 0 ? (
            <p className="text-sm text-muted">Nobody else in this project can check it yet. Invite a teammate in Settings.</p>
          ) : (
            <fieldset className="max-h-60 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
              <legend className="sr-only">Teammates</legend>
              {people.map((x) => (
                <label key={x.user.id} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-subtle">
                  <input type="checkbox" checked={picked.includes(x.user.id)} onChange={() => toggle(x.user.id)} className="accent-[var(--c-accent)]" />
                  <span className="min-w-0 flex-1 truncate text-fg">{x.user.name}</span>
                  <span className="text-xs text-muted">{x.role}</span>
                </label>
              ))}
            </fieldset>
          )}
          <Textarea label="Note (optional)" rows={2} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} placeholder="Please rerun the eval with another seed." />
          <ErrorBox error={m.error} />
        </div>
      )}
    </Modal>
  );
}
