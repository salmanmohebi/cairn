/**
 * Checked results (PLAN C3, decision D5; Lane 2 trust M2 + D2): a person other than the author
 * checks a result. The check card compares the numbers of the claim with the run metrics, shows
 * the default tick boxes (with hints) and what changed since the last check. The check pins the
 * version it approved; a later edit makes the chip "Needs a new check: edited after check".
 * Agents and the author ask a teammate instead.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, History, UserCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import { useMe, useMembers } from "@/api/core";
import type { Result } from "@/api/log";
import { Button, ErrorBox, Modal, Textarea, TimeAgo, type MenuItem } from "@/components";
import { CHECK_ITEM_LABELS } from "@/components/TrustChip";
import { useCheckCard, useConfirmPaper, usePatchResult, type CheckCard, type FieldChange, type NumberCheck, type TrustResult } from "./resultTrust";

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
 * The check action as ONE "…" menu item (with its dialog): "Check this result" (or "Check
 * again") for a teammate who may check it, "Request a check" for everyone else (the author, agents).
 */
export function useCheckActions(slug: string, result: Result | undefined, canWrite: boolean): { items: MenuItem[]; modals: React.ReactNode; canCheck: boolean; startCheck: () => void } {
  const { data: me } = useMe();
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  const startCheck = () => setChecking(true);
  if (!result) return { items: [], modals: null, canCheck: false, startCheck };
  // the same rules as useCheckBlocker (a teammate who did not write it, not an agent)
  const blocker = !me?.user || me.agent || result.created_by.user?.id === me.user.id ? "blocked" : null;
  const checked = result.status === "checked" || !!result.checked_at;
  const items: MenuItem[] =
    canWrite && result.status !== "retracted"
      ? [
          blocker === null
            ? { label: checked ? "Check again" : "Check this result", icon: <BadgeCheck size={14} />, onClick: () => setChecking(true) }
            : { label: "Request a check", icon: <UserCheck size={14} />, onClick: () => setAsking(true) },
        ]
      : [];
  const modals = (
    <>
      <CheckModal slug={slug} result={result} open={checking} onClose={() => setChecking(false)} />
      <RequestCheckModal slug={slug} result={result} open={asking} onClose={() => setAsking(false)} />
    </>
  );
  return { items, modals, canCheck: blocker === null, startCheck };
}

function fmtValue(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "string") return v.length > 160 ? `${v.slice(0, 160)}…` : v;
  return JSON.stringify(v);
}

/** The lines of a text that were removed and added (enough to see what an edit did). */
function TextChange({ before, after }: { before: string; after: string }) {
  const a = before.split("\n");
  const b = after.split("\n");
  const gone = a.filter((line) => line.trim() && !b.includes(line));
  const added = b.filter((line) => line.trim() && !a.includes(line));
  return (
    <div className="mt-1 space-y-0.5 font-mono text-meta">
      {gone.map((line, i) => (
        <p key={`g${i}`} className="break-words text-danger">
          <span className="sr-only">Removed: </span>− {fmtValue(line)}
        </p>
      ))}
      {added.map((line, i) => (
        <p key={`a${i}`} className="break-words text-ok">
          <span className="sr-only">Added: </span>+ {fmtValue(line)}
        </p>
      ))}
      {gone.length === 0 && added.length === 0 && <p className="text-muted">Only the order or spacing of lines changed.</p>}
    </div>
  );
}

/** "What changed since the check": one row per changed field, and the file history. */
function ChangesList({ slug, changes, file }: { slug: string; changes: FieldChange[]; file?: string | null }) {
  return (
    <div className="space-y-2">
      {changes.length === 0 ? (
        <p className="text-sm text-muted">Nothing changed since the check.</p>
      ) : (
        <ul className="divide-y divide-line text-sm">
          {changes.map((c, i) => (
            <li key={i} className="py-2">
              <p className="font-medium text-fg">{c.label}</p>
              {typeof c.before === "string" && typeof c.after === "string" ? (
                <TextChange before={c.before} after={c.after} />
              ) : (
                <>
                  {c.before !== undefined && c.before !== null && (
                    <p className="break-words text-muted">
                      <span className="sr-only">Before: </span>
                      <del>{fmtValue(c.before)}</del>
                    </p>
                  )}
                  {c.after !== undefined && c.after !== null && (
                    <p className="break-words text-fg">
                      <span className="sr-only">Now: </span>
                      {fmtValue(c.after)}
                    </p>
                  )}
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {file && (
        <Link to={`/p/${slug}/files/${file}?tab=history`} className="inline-flex items-center gap-1 text-sm text-accent underline">
          <History size={14} aria-hidden /> Open the file history
        </Link>
      )}
    </div>
  );
}

/** Numbers of the claim against the run metrics: "claim 0.91 / unet logged val_iou 0.89: mismatch". */
function NumberList({ numbers }: { numbers: NumberCheck[] }) {
  if (numbers.length === 0) return null;
  return (
    <ul className="space-y-1 text-sm">
      {numbers.map((n, i) => (
        <li key={i} className="flex items-start gap-2">
          <span className={n.verdict === "match" ? "text-ok" : n.verdict === "mismatch" ? "text-danger" : "text-muted"} aria-hidden>
            {n.verdict === "match" ? "✓" : n.verdict === "mismatch" ? "≠" : "?"}
          </span>
          <span className={n.verdict === "mismatch" ? "text-fg" : "text-muted"}>{n.text}</span>
        </li>
      ))}
    </ul>
  );
}

/** "Edited", "Evidence changed", "A data issue", "Data changed" (capitalised for a sentence start). */
function reasonText(reason: string | null | undefined): string {
  const r = (reason ?? "changed").replace(/ after check$/, "");
  if (r === "data issue") return "A data issue was found";
  return r.charAt(0).toUpperCase() + r.slice(1);
}

/**
 * The trust line under the title: the one chip, the check note, and the reasons to look again
 * (numbers that do not match the runs, what changed since the check, papers a person must
 * confirm). Quiet when all is fine.
 */
export function TrustLine({ slug, result }: { slug: string; result: TrustResult }) {
  const card = useCheckCard(slug, result.id);
  const confirm = useConfirmPaper(slug);
  const [showChanges, setShowChanges] = useState(false);
  const t = result.trust;
  if (!t) return null;
  const data: CheckCard | undefined = card.data;
  const mismatches = (data?.numbers ?? []).filter((n) => n.verdict === "mismatch");
  const since = data?.since_check;
  const unconfirmed = (data?.papers ?? []).filter((p) => p.state === "not_found");
  return (
    <div className="space-y-1.5">
      {(t.state === "checked" || t.state === "needs_check") && (
        <div className="text-sm text-muted">
          {/* the chip itself is the header status: here only when, why and what changed */}
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
            {t.state === "needs_check" ? (
              <span>
                <span className="text-fg">{reasonText(t.reason)}</span>
                {t.by ? ` after ${t.by.name}’s check` : " after the check"}
                {t.at && (
                  <>
                    {" "}
                    (<TimeAgo date={t.at} />)
                  </>
                )}
                .
              </span>
            ) : (
              t.at && (
                <span>
                  Checked <TimeAgo date={t.at} />.
                </span>
              )
            )}
            {t.state === "needs_check" && since?.pinned && (
              <button type="button" onClick={() => setShowChanges(true)} className="text-accent underline">
                What changed
              </button>
            )}
          </p>
          {(t.note || (t.items && t.items.length > 0)) && (
            <p className="mt-0.5 min-w-0 break-words text-meta">
              {t.note && <span>“{t.note}”</span>}
              {t.items && t.items.length > 0 && <span>{t.note ? " · " : ""}{t.items.map((k) => CHECK_ITEM_LABELS[k] ?? k).join(", ")}</span>}
            </p>
          )}
        </div>
      )}
      {mismatches.length > 0 && (
        <div role="note" className="text-sm text-muted">
          <span className="font-medium text-fg">{mismatches.length === 1 ? "A number in the claim does not match the runs:" : `${mismatches.length} numbers in the claim do not match the runs:`}</span>
          <NumberList numbers={mismatches} />
        </div>
      )}
      {unconfirmed.map((p) => (
        <p key={p.ref} role="note" className="flex flex-wrap items-center gap-2 text-sm text-muted">
          <span>
            Paper “{p.title}”: <span className="text-warn">{p.text}</span>
          </span>
          <Button size="sm" variant="ghost" loading={confirm.isPending} onClick={() => confirm.mutate(p.ref.split(":")[1])}>
            Confirm it exists
          </Button>
        </p>
      ))}
      <ErrorBox error={confirm.error} />
      <Modal open={showChanges} onClose={() => setShowChanges(false)} title="What changed since the check">
        {since && <ChangesList slug={slug} changes={since.changes} file={since.file} />}
      </Modal>
    </div>
  );
}

export function CheckModal({ slug, result, open, onClose }: { slug: string; result: TrustResult; open: boolean; onClose: () => void }) {
  const card = useCheckCard(slug, result.id, open);
  const m = usePatchResult(slug, result.id);
  const [note, setNote] = useState("");
  const [ticked, setTicked] = useState<string[]>([]);
  useEffect(() => {
    if (open) {
      setNote("");
      setTicked([]);
      m.reset();
    }
  }, [open]); // reset when opened
  const ready = !!note.trim() || ticked.length > 0;
  const submit = () => ready && m.mutate({ status: "checked", check_note: note.trim(), check_items: ticked }, { onSuccess: onClose });
  const data = card.data;
  const toggle = (k: string) => setTicked((cur) => (cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]));
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Check this result"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!ready || data?.can_check === false} onClick={submit} title={data?.blocker ?? undefined}>
            Mark checked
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
      >
        <div>
          <p className="text-meta text-muted">Claim</p>
          <p className="font-medium text-fg">{result.title}</p>
        </div>
        {card.isLoading && <p className="text-sm text-muted">Comparing with the runs…</p>}
        {data && data.numbers.length > 0 && (
          <section aria-labelledby="check-numbers">
            <h2 id="check-numbers" className="mb-1 text-sm font-semibold text-muted">
              Numbers in the claim
            </h2>
            <NumberList numbers={data.numbers} />
          </section>
        )}
        {data?.since_check?.pinned && data.since_check.changes.length > 0 && (
          <section aria-labelledby="check-changes">
            <h2 id="check-changes" className="mb-1 text-sm font-semibold text-muted">
              Changed since the last check
            </h2>
            <ChangesList slug={slug} changes={data.since_check.changes} file={data.since_check.file} />
          </section>
        )}
        {data && data.papers.some((p) => p.state === "not_found") && (
          <p role="note" className="text-sm text-warn">
            {data.papers.filter((p) => p.state === "not_found").length} paper(s) in the evidence were not found: a person must confirm them.
          </p>
        )}
        {data?.blocker && <ErrorBox error={data.blocker} />}
        <fieldset>
          <legend className="mb-1 text-sm font-semibold text-muted">What did you check?</legend>
          <div className="space-y-1">
            {(data?.items ?? Object.entries(CHECK_ITEM_LABELS).map(([key, label]) => ({ key, label, hint: "" }))).map((it) => (
              <label key={it.key} className="flex cursor-pointer items-start gap-2 rounded-control px-1 py-1 text-sm hover:bg-subtle">
                <input type="checkbox" checked={ticked.includes(it.key)} onChange={() => toggle(it.key)} className="mt-0.5 accent-[var(--c-accent)]" />
                <span className="min-w-0">
                  <span className="text-fg">{it.label}</span>
                  {it.hint && <span className="block text-meta break-words text-muted">{it.hint}</span>}
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        <Textarea
          label="Note"
          hint="One line, so others know what the check covers. A note or a tick is needed."
          rows={2}
          value={note}
          maxLength={5000}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
          }}
          placeholder="Reran the eval with seed 2; numbers match within 0.01."
        />
        <p className="text-meta text-muted">The check keeps this version. If the result or its evidence changes later, it shows “Needs a new check”.</p>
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
