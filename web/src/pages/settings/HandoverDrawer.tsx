import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import type { Project } from "@/api/core";
import type { MemberV2 } from "@/api/sharing";
import { Button, ErrorBox, Modal, Select, Spinner } from "@/components";
import { statusWord } from "@/components/StatusBadge";

/**
 * Remove a member, or leave, without losing their open work (release 0.2.0, handover).
 *
 * It replaces the plain "Remove Lena?" dialog. It lists the person's open work (tasks, data
 * issues, ideas, running steps, datasets, unchecked results, agent tokens) and hands it to
 * another member in one action, then removes the person. With nothing open it is the plain
 * confirm dialog ("Remove" / "Leave"). The rules are in src/cairn/handover.py; the twins are
 * MCP `handover` (list) and `cairn handover <person> --to <person>`.
 *
 * Use: <HandoverDrawer project={project} member={m} isSelf={...} onClose={...} onDone={(left) => ...} />
 */

export type HandoverKind = "tasks" | "issues" | "ideas" | "steps" | "datasets" | "results" | "tokens";

export type HandoverItem = {
  kind: HandoverKind;
  type: string;
  id: string;
  ref: string;
  title: string;
  status: string;
  url: string;
  note: string;
};

export type Handover = {
  person: { id: string; name: string };
  handle: string | null;
  total: number;
  summary: string;
  counts: Record<HandoverKind, number>;
  items: Record<HandoverKind, HandoverItem[]>;
  targets: { id: string; name: string }[];
  can_hand_over: boolean;
};

export type HandoverResult = {
  moved: Partial<Record<HandoverKind, number>>;
  total: number;
  steps_stopped: number;
  tokens_revoked: number;
  tokens_narrowed: number;
  doc: { id: string; title: string; url: string } | null;
  removed: boolean;
  message: string;
};

const KINDS: { kind: HandoverKind; label: string }[] = [
  { kind: "tasks", label: "Tasks" },
  { kind: "issues", label: "Data issues" },
  { kind: "ideas", label: "Ideas" },
  { kind: "steps", label: "Running steps" },
  { kind: "datasets", label: "Datasets" },
  { kind: "results", label: "Results not checked yet" },
  { kind: "tokens", label: "Agent tokens" },
];
const SHOWN = 5;

export function useHandover(slug: string, userId: string | undefined) {
  return useQuery({
    queryKey: ["project", slug, "handover", userId ?? ""],
    queryFn: () => api.get<Handover>(`/projects/${slug}/members/${userId}/handover`),
    enabled: !!userId,
    staleTime: 0,
  });
}

function useHandoverActions(slug: string) {
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries();
  const handOver = useMutation({
    mutationFn: ({ userId, ...body }: { userId: string; to: string; stop_steps: boolean; remove: boolean }) =>
      api.post<HandoverResult>(`/projects/${slug}/members/${userId}/handover`, body),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: ({ userId, skip }: { userId: string; skip: boolean }) => api.del(`/projects/${slug}/members/${userId}`, skip ? { handover: "skip" } : undefined),
    onSuccess: done,
  });
  return { handOver, remove };
}

export function HandoverDrawer({
  project,
  member,
  isSelf,
  onClose,
  onDone,
}: {
  project: Project;
  member: MemberV2 | null;
  isSelf: boolean;
  onClose: () => void;
  /** after the person was removed; `left` = you left the project yourself */
  onDone: (left: boolean) => void;
}) {
  const slug = project.slug;
  const userId = member?.user.id;
  const q = useHandover(slug, userId);
  const { handOver, remove } = useHandoverActions(slug);
  const [to, setTo] = useState("");
  const [stopSteps, setStopSteps] = useState(false);
  const [result, setResult] = useState<HandoverResult | null>(null);
  const data = q.data;
  const name = member?.user.name ?? "";

  useEffect(() => {
    // a fresh start each time the dialog opens for someone
    setTo("");
    setStopSteps(false);
    setResult(null);
    handOver.reset();
    remove.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  const close = () => {
    if (result) onDone(false);
    else onClose();
  };
  const busy = handOver.isPending || remove.isPending;
  const open = !!member;
  const hasWork = !!data && data.total > 0;
  const verb = isSelf ? "Leave" : "Remove";

  const doRemove = (skip: boolean) => {
    if (!userId) return;
    remove.mutate({ userId, skip }, { onSuccess: () => onDone(isSelf) });
  };
  const doHandOver = () => {
    if (!userId || !to) return;
    handOver.mutate(
      { userId, to, stop_steps: stopSteps, remove: true },
      {
        onSuccess: (res) => {
          if (isSelf) onDone(true);
          else setResult(res);
        },
      },
    );
  };

  const title = result ? `${name} was removed` : isSelf ? "Leave this project?" : `Remove ${name}?`;
  const footer = result ? (
    <Button variant="primary" onClick={close}>
      Done
    </Button>
  ) : !data ? (
    <Button onClick={onClose}>Cancel</Button>
  ) : hasWork ? (
    // one wrapping row: on a phone the two buttons go on two lines
    <div className="flex w-full flex-wrap justify-end gap-2">
      <Button disabled={busy} loading={remove.isPending} onClick={() => doRemove(true)}>
        {verb} without handover
      </Button>
      <Button variant="primary" disabled={!to || busy} loading={handOver.isPending} onClick={doHandOver}>
        Hand over and {verb.toLowerCase()}
      </Button>
    </div>
  ) : (
    <>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="danger" loading={remove.isPending} onClick={() => doRemove(false)}>
        {verb}
      </Button>
    </>
  );

  return (
    <Modal open={open} onClose={close} title={title} size={hasWork && !result ? "lg" : "sm"} footer={footer}>
      {result ? (
        <div className="space-y-2 text-sm">
          <p className="text-fg">{result.message}</p>
          {result.doc && (
            <p className="text-muted">
              Everything is listed in{" "}
              <Link to={result.doc.url} className="text-accent hover:underline" onClick={() => onDone(false)}>
                {result.doc.title}
              </Link>
              .{" "}
              {result.removed
                ? `${name} can no longer open this project. Ask them for the known quirks and next steps, and add them there.`
                : `Ask ${name} to fill in the known quirks and next steps there.`}
            </p>
          )}
        </div>
      ) : q.isLoading ? (
        <Spinner label="Looking for open work…" />
      ) : q.error ? (
        <ErrorBox error={q.error} />
      ) : !data ? null : !hasWork ? (
        <>
          <p className="text-sm text-muted">
            {isSelf ? "You lose access to this project unless it is public. An owner can add you again." : "They lose access to this project. What they wrote stays."}
          </p>
          <p className="mt-2 text-sm text-muted">{isSelf ? "You have" : `${name} has`} no open work here.</p>
        </>
      ) : (
        <HandoverBody data={data} name={isSelf ? "You" : name} isSelf={isSelf} to={to} setTo={setTo} stopSteps={stopSteps} setStopSteps={setStopSteps} />
      )}
      <ErrorBox error={handOver.error ?? remove.error} className="mt-3" />
    </Modal>
  );
}

function HandoverBody({
  data,
  name,
  isSelf,
  to,
  setTo,
  stopSteps,
  setStopSteps,
}: {
  data: Handover;
  name: string;
  isSelf: boolean;
  to: string;
  setTo: (v: string) => void;
  stopSteps: boolean;
  setStopSteps: (v: boolean) => void;
}) {
  const target = data.targets.find((t) => t.id === to)?.name ?? "the new person";
  const whose = isSelf ? "your" : `${data.person.name}'s`;
  return (
    <div className="space-y-4 text-sm">
      <p className="text-fg">
        {name} {isSelf ? "have" : "has"} open work here: {data.summary}. Hand it over so nothing gets lost.
      </p>
      <div className="max-h-[40vh] space-y-3 overflow-y-auto rounded-card border border-line px-3 py-2.5 sm:max-h-[45vh]">
        {KINDS.filter(({ kind }) => data.counts[kind] > 0).map(({ kind, label }) => (
          <section key={kind} aria-label={label}>
            <h3 className="text-meta font-medium text-muted">
              {label} · {data.counts[kind]}
            </h3>
            <ul className="mt-1 space-y-0.5">
              {data.items[kind].slice(0, SHOWN).map((i) => (
                <li key={i.id} className="flex min-w-0 items-baseline gap-2">
                  {i.url ? (
                    <Link to={i.url} className="min-w-0 truncate text-fg hover:text-accent hover:underline">
                      {i.title}
                    </Link>
                  ) : (
                    <span className="min-w-0 truncate text-fg">{i.title}</span>
                  )}
                  <span className="shrink-0 text-meta text-muted">{[i.type === "token" ? "" : statusWord(i.status), i.note].filter(Boolean).join(" · ")}</span>
                </li>
              ))}
              {data.items[kind].length === 0 && kind === "tokens" && <li className="text-muted">Only owners and the person see their names.</li>}
              {data.counts[kind] > Math.min(SHOWN, data.items[kind].length) && data.items[kind].length > 0 && (
                <li className="text-meta text-muted">and {data.counts[kind] - Math.min(SHOWN, data.items[kind].length)} more</li>
              )}
            </ul>
          </section>
        ))}
      </div>
      {data.targets.length === 0 ? (
        <p className="rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-fg">Nobody else can take over: only owners and editors can. Make someone an editor first.</p>
      ) : (
        <Select
          label="Hand over to"
          value={to}
          onChange={(e) => setTo(e.target.value)}
          placeholder="Pick a member"
          options={data.targets.map((t) => ({ value: t.id, label: t.name }))}
        />
      )}
      {data.counts.steps > 0 && (
        <label className="flex items-start gap-2 text-fg">
          <input type="checkbox" className="mt-0.5 accent-accent" checked={stopSteps} onChange={(e) => setStopSteps(e.target.checked)} />
          <span>
            Mark {whose} running steps as stopped
            <span className="block text-meta text-muted">Leave it off when the work still runs, for example a job on the cluster.</span>
          </span>
        </label>
      )}
      <p className="text-meta text-muted">
        Tasks, data issues and ideas move to {target}. Steps, datasets and results keep their author; {target} follows them and becomes the person to ask.
        {data.counts.tokens > 0 && ` ${isSelf ? "Your" : `${data.person.name}'s`} agent tokens stop working in this project.`} A Handover doc lists everything.
      </p>
    </div>
  );
}
