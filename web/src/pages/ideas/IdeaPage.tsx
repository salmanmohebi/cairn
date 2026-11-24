/** One idea: the idea, motivation, hypothesis, expected outcome; votes, status workflow, owner,
 *  tags, sub-ideas, "Test this idea", linked evidence and discussion (module I). */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import clsx from "clsx";
import { ArrowRight, FlaskConical, GitBranch, Link2, Pencil, Plus, Search, StickyNote, Trash, Unlink } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, ApiError, errorMessage } from "@/api/client";
import { STAGES, useCanContribute, useCanWrite, useMe, useProjectSlug, useRemoveLink, type EntityType, type Page, type SearchHit } from "@/api/core";
import {
  EFFORT_LABELS,
  IDEA_NEXT,
  IDEA_STATUS_HELP,
  IDEA_STATUS_LABELS,
  RISK_LABELS,
  useAddEvidence,
  useDeleteIdea,
  useIdea,
  useTestIdea,
  useUpdateIdea,
  type Effort,
  type EvidenceItem,
  type IdeaDetail,
  type IdeaPatch,
  type IdeaStatus,
  type Risk,
} from "@/api/ideas";
import {
  ActorBadge,
  Badge,
  Button,
  ButtonLink,
  EmptyState,
  EntityPageShell,
  ErrorBox,
  Input,
  DocumentView,
  Markdown,
  MentionTextarea,
  Modal,
  PageSpinner,
  Select,
  Spinner,
  StatusBadge,
  TimeAgo,
  typeLabel,
 } from "@/components";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { useLite } from "@/layout/lite";
import { effortOptions, NewIdeaModal, parseTags, riskOptions, statusOptions, TagChips, useOwnerOptions, VoteControl } from "./shared";

export default function IdeaPage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const { data: idea, isLoading, error } = useIdea(slug, number);

  if (isLoading) return <PageSpinner label="Loading idea…" />;
  if (error || !idea) {
    const missing = error instanceof ApiError && error.status === 404;
    return missing ? (
      <EmptyState title="Idea not found" action={<ButtonLink to={`/p/${slug}/ideas`}>Back to ideas</ButtonLink>}>
        There is no idea #{number} in this project. It may have been deleted.
      </EmptyState>
    ) : (
      <ErrorBox error={error ?? "Could not load the idea."} />
    );
  }
  return <IdeaView slug={slug} idea={idea} />;
}

const SOURCE_LABELS: Record<string, string> = { web: "Web", meeting: "Meeting", agent: "Agent", brainstorm: "Brainstorm" };

function IdeaView({ slug, idea }: { slug: string; idea: IdeaDetail }) {
  const canWrite = useCanWrite(slug);
  const canVote = useCanContribute(slug);
  const navigate = useNavigate();
  const key = String(idea.number);
  const update = useUpdateIdea(slug, key);
  const [editing, setEditing] = useState(false);
  const [testing, setTesting] = useState(false);
  const [subIdea, setSubIdea] = useState(false);
  const [linking, setLinking] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const save = (patch: IdeaPatch) => update.mutate(patch);
  const next = IDEA_NEXT[idea.status];
  const [lite] = useLite();
  const properties = useIdeaProperties(slug, idea, canWrite, save, update.isPending, lite);
  // every text part is a document view (notes in the margin); the page notes go with the first one with text
  const parts = [
    { field: "body", title: "The idea", text: idea.body },
    { field: "motivation", title: "Motivation", text: idea.motivation, empty: "Why is this worth trying?" },
    { field: "hypothesis", title: "Hypothesis", text: idea.hypothesis, empty: "What do we expect to be true?" },
    { field: "expected_outcome", title: "Expected outcome", text: idea.expected_outcome, empty: "What would success look like?" },
  ] as const;

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="idea"
      targetId={idea.id}
      breadcrumbs={[
        { label: "Ideas", to: `/p/${slug}/ideas` },
        ...(idea.parent ? [{ label: `#${idea.parent.number}`, to: `/p/${slug}/ideas/${idea.parent.number}` }] : []),
        { label: `#${idea.number}` },
      ]}
      title={
        lite ? (
          <span className={clsx(idea.status === "rejected" && "text-muted")}>
            <span className="mr-2 font-normal text-muted">#{idea.number}</span>
            {idea.title}
          </span>
        ) : (
        <span className="flex items-start gap-3">
          <span className="hidden sm:block">
            <VoteControl slug={slug} idea={idea} canVote={canVote} />
          </span>
          <span className={clsx("min-w-0", idea.status === "rejected" && "text-muted")}>
            <span className="mr-2 font-normal text-muted">#{idea.number}</span>
            {idea.title}
          </span>
        </span>
        )
      }
      badges={
        <>
          <span className="sm:hidden">
            <VoteControl slug={slug} idea={idea} canVote={canVote} compact />
          </span>
          <StatusBadge status={idea.status} />
          {idea.effort && <Badge>{EFFORT_LABELS[idea.effort]} effort</Badge>}
          {idea.risk && <Badge tone={idea.risk === "high" ? "danger" : idea.risk === "medium" ? "warn" : "neutral"}>{RISK_LABELS[idea.risk]} risk</Badge>}
          <TagChips tags={idea.tags} />
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          {lite && (
            <span className="mr-2">
              <VoteControl slug={slug} idea={idea} canVote={canVote} compact />
            </span>
          )}
          Proposed by <ActorBadge actor={idea.created_by} size="sm" /> <TimeAgo date={idea.created_at} />
          {idea.source !== "web" && <span>· from {SOURCE_LABELS[idea.source]?.toLowerCase() ?? idea.source}</span>}
        </span>
      }
      actions={
        canWrite && (
          <>
            <Button variant="primary" icon={<FlaskConical size={15} />} onClick={() => setTesting(true)}>
              Test this idea
            </Button>
          </>
        )
      }
      moreItems={
        canWrite
          ? [
              ...(lite ? [] : [{ label: "Edit the idea", icon: <Pencil size={14} />, onClick: () => setEditing(true) }]),
              { label: "Add a sub-idea", icon: <GitBranch size={14} />, onClick: () => setSubIdea(true) },
              { divider: true },
              { label: "Delete idea", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
            ]
          : undefined
      }
      liteActions={
        canWrite &&
        !editing && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      liteMoreItems={
        canWrite
          ? [
              { label: "Test this idea", icon: <FlaskConical size={14} />, onClick: () => setTesting(true) },
              { label: "Link evidence", icon: <Link2 size={14} />, onClick: () => setLinking(true) },
              ...next.map((st) => ({ label: `Move to “${IDEA_STATUS_LABELS[st]}”`, icon: <ArrowRight size={14} />, onClick: () => save({ status: st }) })),
            ]
          : undefined
      }
      properties={properties}
    >
      {update.error && <ErrorBox error={errorMessage(update.error)} />}

      {canWrite && next.length > 0 && !editing && !lite && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-subtle/60 px-3 py-2 text-sm">
          <span className="text-muted">Next step:</span>
          {next.map((s) => (
            <Button key={s} size="sm" variant="secondary" icon={<ArrowRight size={13} />} onClick={() => save({ status: s })} loading={update.isPending && update.variables?.status === s} title={IDEA_STATUS_HELP[s]}>
              {IDEA_STATUS_LABELS[s]}
            </Button>
          ))}
        </div>
      )}

      {editing ? (
        <EditIdea slug={slug} idea={idea} onDone={() => setEditing(false)} />
      ) : lite ? (
        // Lite: all parts in one document view (one margin for the notes, like one Google Doc)
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "idea", id: idea.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          lite
          sections={parts
            .filter((part) => part.field === "body" || part.text.trim() || canWrite)
            .map((part) => ({
              field: part.field === "body" ? undefined : part.field,
              title: <h2 className="mb-1.5 text-sm font-semibold text-muted">{part.title}</h2>,
              markdown: part.text,
              onEdit: (text: string) => update.mutateAsync({ [part.field]: text }),
              empty: canWrite ? (
                <button type="button" onClick={() => setEditing(true)} className="text-sm text-muted italic hover:text-accent">
                  {"empty" in part ? part.empty : "No description yet."} <span className="not-italic underline">Add</span>
                </button>
              ) : (
                <p className="text-sm text-muted italic">Not written yet.</p>
              ),
            }))}
        />
      ) : (
        <div className="space-y-6">
          {parts.map((part) =>
            part.field === "body" || part.text.trim() ? (
              <section key={part.field}>
                <h2 className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">{part.title}</h2>
                <DocumentView
                  projectSlug={slug}
                  markdown={part.text}
                  target={{ type: "idea", id: idea.id }}
                  field={part.field === "body" ? undefined : part.field}
                  variant="plain"
                  editable={canWrite}
                  onEdit={(text) => update.mutateAsync({ [part.field]: text })}
                  showEdit={false}
                  historyHref={part.field === "body" ? undefined : null}
                  empty={
                    canWrite ? (
                      <button type="button" onClick={() => setEditing(true)} className="text-sm text-muted italic hover:text-accent">
                        No description yet. <span className="not-italic underline">Add</span>
                      </button>
                    ) : (
                      <p className="text-sm text-muted italic">Not written yet.</p>
                    )
                  }
                />
              </section>
            ) : (
              <Section key={part.field} title={part.title} body={part.text} slug={slug} empty={"empty" in part ? part.empty : ""} canWrite={canWrite} onEdit={() => setEditing(true)} />
            ),
          )}
        </div>
      )}

      <EvidenceSection slug={slug} idea={idea} canWrite={canWrite} adding={linking} setAdding={setLinking} lite={lite} />
      {!(lite && idea.sub_ideas.length === 0) && <SubIdeas slug={slug} idea={idea} canWrite={canWrite} onAdd={() => setSubIdea(true)} lite={lite} />}
      {idea.source_notes.length > 0 && <SourceNotes slug={slug} idea={idea} />}

      <TestIdeaModal slug={slug} idea={idea} open={testing} onClose={() => setTesting(false)} />
      <NewIdeaModal slug={slug} open={subIdea} onClose={() => setSubIdea(false)} parent={{ number: idea.number, title: idea.title }} onCreated={(i) => navigate(`/p/${slug}/ideas/${i.number}`)} />
      <DeleteIdeaModal slug={slug} idea={idea} open={confirmDelete} onClose={() => setConfirmDelete(false)} />
    </EntityPageShell>
  );
}

/** An empty text part: "Add" opens the edit form. (Parts with text are document views.) */
function Section({ title, body, slug, empty, canWrite, onEdit }: { title: string; body: string; slug: string; empty: string; canWrite: boolean; onEdit: () => void }) {
  return (
    <section>
      <h2 className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">{title}</h2>
      {body.trim() ? (
        <Markdown projectSlug={slug}>{body}</Markdown>
      ) : canWrite ? (
        <button type="button" onClick={onEdit} className="text-sm text-muted italic hover:text-accent">
          {empty} <span className="not-italic underline">Add</span>
        </button>
      ) : (
        <p className="text-sm text-muted italic">Not written yet.</p>
      )}
    </section>
  );
}

function EditIdea({ slug, idea, onDone }: { slug: string; idea: IdeaDetail; onDone: () => void }) {
  const update = useUpdateIdea(slug, String(idea.number));
  const [title, setTitle] = useState(idea.title);
  const [body, setBody] = useState(idea.body);
  const [motivation, setMotivation] = useState(idea.motivation);
  const [hypothesis, setHypothesis] = useState(idea.hypothesis);
  const [expected, setExpected] = useState(idea.expected_outcome);
  const submit = () => {
    if (!title.trim()) return;
    update.mutate({ title: title.trim(), body, motivation, hypothesis, expected_outcome: expected }, { onSuccess: onDone });
  };
  return (
    <form
      className="space-y-3 rounded-lg border border-line bg-surface p-4"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        if (e.key === "Escape") onDone();
      }}
    >
      <Input label="Idea in one line" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus maxLength={500} />
      <MentionTextarea projectSlug={slug} label="The idea" hint={<>Markdown works. Ctrl/⌘ + Enter saves. <FormattingHelp /></>} rows={6} value={body} onChange={(e) => setBody(e.target.value)} />
      <MentionTextarea projectSlug={slug} label="Motivation" rows={3} value={motivation} onChange={(e) => setMotivation(e.target.value)} />
      <MentionTextarea projectSlug={slug} label="Hypothesis" rows={3} value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} />
      <MentionTextarea projectSlug={slug} label="Expected outcome" rows={3} value={expected} onChange={(e) => setExpected(e.target.value)} />
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={update.isPending} disabled={!title.trim()}>
          Save
        </Button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- side properties

/** The properties box (Full: side column; Lite: status in the header, votes, owner, effort and risk under the title). */
function useIdeaProperties(slug: string, idea: IdeaDetail, canWrite: boolean, onSave: (p: IdeaPatch) => void, saving: boolean, lite: boolean): PropertiesPanelProps {
  const owners = useOwnerOptions(slug);
  // Lite: the votes are in the meta line; the owner is under the title only when it is not the author
  const ownerIsAuthor = !!idea.owner_user_id && idea.owner_user_id === idea.created_by?.user?.id;
  return {
      title: "Idea properties",
      canEdit: canWrite,
      saving,
      rows: [
        { label: "Status", value: <StatusBadge status={idea.status} />, edit: { type: "select", value: idea.status, options: statusOptions, onChange: (v) => onSave({ status: v as IdeaStatus }) } },
        {
          label: "Votes",
          hidden: lite,
          value: (
            <span className="tabular-nums">
              <span className="font-semibold">{idea.score}</span> <span className="text-muted">({idea.up} up, {idea.down} down)</span>
            </span>
          ),
        },
        {
          label: "Owner",
          inline: lite ? !!idea.owner && !ownerIsAuthor : undefined,
          value: idea.owner ? <ActorBadge actor={{ user: idea.owner, agent: null }} size="sm" /> : lite ? undefined : <span className="text-muted">Nobody</span>,
          edit: { type: "select", value: idea.owner_user_id ?? "", options: owners, placeholder: "Nobody", onChange: (v) => onSave({ owner_user_id: v || null }) },
        },
        {
          label: "Effort",
          inline: lite ? !!idea.effort : undefined,
          value: idea.effort ? EFFORT_LABELS[idea.effort] : lite ? undefined : <span className="text-muted">Not set</span>,
          edit: { type: "select", value: idea.effort ?? "", options: effortOptions, placeholder: "Not set", onChange: (v) => onSave({ effort: (v || null) as Effort | null }) },
        },
        {
          label: "Risk",
          inline: lite ? !!idea.risk : undefined,
          value: idea.risk ? RISK_LABELS[idea.risk] : lite ? undefined : <span className="text-muted">Not set</span>,
          edit: { type: "select", value: idea.risk ?? "", options: riskOptions, placeholder: "Not set", onChange: (v) => onSave({ risk: (v || null) as Risk | null }) },
        },
        {
          label: "Tags",
          value: idea.tags.length ? <TagChips tags={idea.tags} /> : undefined,
          edit: {
            type: "text",
            value: idea.tags.join(", "),
            placeholder: "data, model",
            onChange: (v) => {
              const next = parseTags(v);
              if (next.join(",") !== idea.tags.join(",")) onSave({ tags: next });
            },
          },
        },
        {
          label: "Part of",
          hidden: !idea.parent,
          value: idea.parent && (
            <Link to={`/p/${slug}/ideas/${idea.parent.number}`} className="text-accent hover:underline">
              #{idea.parent.number} {idea.parent.title}
            </Link>
          ),
        },
        { label: "Source", value: SOURCE_LABELS[idea.source] ?? idea.source },
        { label: "Updated", value: <TimeAgo date={idea.updated_at} /> },
      ],
      footer: <p>{IDEA_STATUS_HELP[idea.status]}</p>,
  };
}

// ---------------------------------------------------------------- evidence and tests

const EVIDENCE_TYPES: EntityType[] = ["run", "finding", "paper", "task", "step", "dataset", "decision", "doc", "thread", "idea", "issue"];

function EvidenceSection({ slug, idea, canWrite, adding, setAdding, lite }: { slug: string; idea: IdeaDetail; canWrite: boolean; adding: boolean; setAdding: (on: boolean) => void; lite: boolean }) {
  const remove = useRemoveLink(slug);
  const update = useUpdateIdea(slug, String(idea.number));
  const groups = new Map<string, EvidenceItem[]>();
  for (const e of idea.evidence) {
    const t = e.entity.type;
    groups.set(t, [...(groups.get(t) ?? []), e]);
  }
  const modal = <LinkEvidenceModal slug={slug} idea={idea} open={adding} onClose={() => setAdding(false)} />;
  // Lite: the section only when something is linked ("Link evidence" is in the "…" menu)
  if (lite && idea.evidence.length === 0) return modal;
  return (
    <section className={lite ? "pt-2" : "border-t border-line pt-6"}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className={lite ? "text-sm font-semibold text-muted" : "text-sm font-semibold text-fg"}>Tests and evidence</h2>
        {canWrite && !lite && (
          <div className="flex gap-2">
            {/* "Test this idea" is the main button in the page header (no duplicate here) */}
            <Button size="sm" icon={<Link2 size={13} />} onClick={() => setAdding(true)}>
              Link evidence
            </Button>
          </div>
        )}
      </div>
      {idea.evidence.length === 0 ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-sm text-muted">
          Nothing tests this idea yet. Create a task or a planned run, or link runs, results and papers that support or contradict it.
        </p>
      ) : (
        <div className="space-y-3">
          {[...groups.entries()].map(([type, items]) => (
            <div key={type}>
              <h3 className="mb-1 text-xs font-medium text-muted">{typeLabel(type)}s</h3>
              <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
                {items.map((e) => (
                  <li key={e.link_id} className="flex items-center gap-2 px-3 py-2 text-sm">
                    <Link to={e.entity.url} className="min-w-0 flex-1 truncate text-fg hover:text-accent">
                      {e.entity.title}
                    </Link>
                    {e.note && <span className="hidden truncate text-xs text-muted sm:inline">{e.note}</span>}
                    {e.rel === "evidence" && <Badge tone="info">evidence</Badge>}
                    <StatusBadge status={e.entity.status} />
                    {canWrite && (
                      <button
                        type="button"
                        className="rounded p-1 text-muted hover:bg-subtle hover:text-danger"
                        title="Remove this link"
                        aria-label="Remove this link"
                        onClick={() => remove.mutate(e.link_id, { onSuccess: () => update.reset() })}
                      >
                        <Unlink size={13} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {remove.error && <ErrorBox className="mt-2" error={errorMessage(remove.error)} />}
      {modal}
      <InvalidateOnRemove slug={slug} idea={idea} done={remove.isSuccess} />
    </section>
  );
}

/** After removing a link, refetch the idea (the core hook only refreshes link lists). */
function InvalidateOnRemove({ slug, idea, done }: { slug: string; idea: IdeaDetail; done: boolean }) {
  const { refetch } = useIdea(slug, String(idea.number));
  useEffect(() => {
    if (done) void refetch();
  }, [done, refetch]);
  return null;
}

function LinkEvidenceModal({ slug, idea, open, onClose }: { slug: string; idea: IdeaDetail; open: boolean; onClose: () => void }) {
  const add = useAddEvidence(slug, String(idea.number));
  const [type, setType] = useState<string>("");
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [rel, setRel] = useState<"evidence" | "relates">("evidence");
  const [note, setNote] = useState("");

  useEffect(() => {
    if (!open) return;
    if (!q.trim()) {
      setHits([]);
      setSearching(false);
      return;
    }
    const ctrl = new AbortController();
    const t = setTimeout(async () => {
      setSearching(true);
      try {
        const res = await api.get<Page<SearchHit>>(`/projects/${slug}/search`, { q: q.trim(), types: type || EVIDENCE_TYPES.join(","), limit: 15 }, ctrl.signal);
        setHits(res.items.filter((h) => !(h.type === "idea" && h.id === idea.id)));
      } catch {
        if (!ctrl.signal.aborted) setHits([]);
      } finally {
        if (!ctrl.signal.aborted) setSearching(false);
      }
    }, 200);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [q, type, open, slug, idea.id]);

  const close = () => {
    setQ("");
    setNote("");
    add.reset();
    onClose();
  };
  const linked = new Set(idea.evidence.map((e) => `${e.entity.type}:${e.entity.id}`));

  return (
    <Modal open={open} onClose={close} size="lg" title="Link evidence">
      <div className="space-y-3">
        <p className="text-sm text-muted">Find a run, result, paper or anything else that supports, contradicts or tests this idea.</p>
        <div className="flex flex-wrap gap-2">
          <div className="relative min-w-0 flex-1 basis-48">
            <Search size={15} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
            <Input aria-label="Search" placeholder="Search by title…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" autoFocus />
          </div>
          <Select aria-label="Type" className="sm:w-40" placeholder="Any type" options={EVIDENCE_TYPES.map((t) => ({ value: t, label: typeLabel(t) }))} value={type} onChange={(e) => setType(e.target.value)} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Link as" options={[{ value: "evidence", label: "Evidence (supports or contradicts)" }, { value: "relates", label: "Related (a test, a follow-up…)" }]} value={rel} onChange={(e) => setRel(e.target.value as "evidence" | "relates")} />
          <Input label="Note (optional)" placeholder="e.g. contradicts on glaciers" value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
        <div className="max-h-72 overflow-y-auto rounded-lg border border-line">
          {searching && hits.length === 0 ? (
            <div className="flex justify-center p-6">
              <Spinner />
            </div>
          ) : hits.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted">{q ? "Nothing found." : "Type to search."}</p>
          ) : (
            <ul className="divide-y divide-line">
              {hits.map((h) => {
                const done = linked.has(`${h.type}:${h.id}`);
                return (
                  <li key={`${h.type}:${h.id}`} className="flex items-center gap-2 px-3 py-2 text-sm">
                    <Badge>{typeLabel(h.type)}</Badge>
                    <span className="min-w-0 flex-1 truncate">{h.title}</span>
                    <Button
                      size="sm"
                      variant={done ? "ghost" : "secondary"}
                      disabled={done}
                      loading={add.isPending && add.variables?.ref === `${h.type}:${h.id}`}
                      onClick={() => add.mutate({ ref: `${h.type}:${h.id}`, rel, note })}
                    >
                      {done ? "Linked" : "Link"}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        {add.error && <ErrorBox error={errorMessage(add.error)} />}
        <div className="flex justify-end">
          <Button onClick={close}>Done</Button>
        </div>
      </div>
    </Modal>
  );
}

function TestIdeaModal({ slug, idea, open, onClose }: { slug: string; idea: IdeaDetail; open: boolean; onClose: () => void }) {
  const test = useTestIdea(slug, String(idea.number));
  const navigate = useNavigate();
  const { data: me } = useMe();
  const owners = useOwnerOptions(slug);
  const [kind, setKind] = useState<"task" | "run">("task");
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState<"low" | "normal" | "high">("normal");
  const [stage, setStage] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [group, setGroup] = useState("");
  const [moveToTesting, setMoveToTesting] = useState(true);
  const [openAfter, setOpenAfter] = useState(false);
  const defaultTitle = `Test idea #${idea.number}: ${idea.title}`;
  const early = ["raw", "discussing", "planned"].includes(idea.status);

  const close = () => {
    test.reset();
    setTitle("");
    onClose();
  };
  const submit = () =>
    test.mutate(
      {
        kind,
        title: title.trim() || undefined,
        move_to_testing: moveToTesting,
        ...(kind === "task" ? { priority, stage: (stage || null) as never, assignee_user_id: assignee ?? me?.user?.id ?? null } : { group }),
      },
      {
        onSuccess: (res) => {
          close();
          if (openAfter) navigate(res.created.url);
        },
      },
    );

  return (
    <Modal
      open={open}
      onClose={close}
      size="md"
      title="Test this idea"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={test.isPending} onClick={submit}>
            Create {kind === "task" ? "task" : "planned run"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="What to create">
          {(
            [
              ["task", "A task", "Someone does the work. Shows on the task board."],
              ["run", "A planned run", "An experiment to run. Shows in the runs table."],
            ] as const
          ).map(([k, label, help]) => (
            <button
              key={k}
              type="button"
              role="radio"
              aria-checked={kind === k}
              onClick={() => setKind(k)}
              className={clsx("rounded-lg border p-3 text-left transition-colors", kind === k ? "border-accent bg-accent-soft" : "border-line bg-surface hover:bg-subtle")}
            >
              <div className="text-sm font-medium text-fg">{label}</div>
              <div className="mt-0.5 text-xs text-muted">{help}</div>
            </button>
          ))}
        </div>
        <Input label={kind === "task" ? "Task title" : "Run name"} placeholder={defaultTitle} value={title} onChange={(e) => setTitle(e.target.value)} />
        {kind === "task" ? (
          <div className="grid gap-3 sm:grid-cols-3">
            <Select label="Priority" options={["low", "normal", "high"]} value={priority} onChange={(e) => setPriority(e.target.value as "low" | "normal" | "high")} />
            <Select label="Stage" options={[...STAGES]} placeholder="None" value={stage} onChange={(e) => setStage(e.target.value)} />
            <Select label="Assignee" options={owners} placeholder="Nobody" value={assignee ?? me?.user?.id ?? ""} onChange={(e) => setAssignee(e.target.value)} />
          </div>
        ) : (
          <Input label="Run group (optional)" placeholder="e.g. ablations" value={group} onChange={(e) => setGroup(e.target.value)} />
        )}
        <p className="text-xs text-muted">The hypothesis and expected outcome are copied into the {kind === "task" ? "task" : "run intent"}, and it is linked to this idea.</p>
        {early && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={moveToTesting} onChange={(e) => setMoveToTesting(e.target.checked)} className="accent-[var(--c-accent)]" />
            Move the idea to “Testing”
          </label>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={openAfter} onChange={(e) => setOpenAfter(e.target.checked)} className="accent-[var(--c-accent)]" />
          Open it after creating
        </label>
        {test.error && <ErrorBox error={errorMessage(test.error)} />}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- sub-ideas and source notes

function SubIdeas({ slug, idea, canWrite, onAdd, lite }: { slug: string; idea: IdeaDetail; canWrite: boolean; onAdd: () => void; lite: boolean }) {
  if (idea.sub_ideas.length === 0 && !canWrite) return null;
  return (
    <section className={lite ? "pt-2" : "border-t border-line pt-6"}>
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className={lite ? "text-sm font-semibold text-muted" : "text-sm font-semibold text-fg"}>Sub-ideas</h2>
        {canWrite && !lite && (
          <Button size="sm" icon={<Plus size={13} />} onClick={onAdd}>
            Add sub-idea
          </Button>
        )}
      </div>
      {idea.sub_ideas.length === 0 ? (
        <p className="text-sm text-muted">Split a big idea into smaller ones you can test one by one.</p>
      ) : (
        <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
          {idea.sub_ideas.map((s) => (
            <li key={s.id}>
              <Link to={`/p/${slug}/ideas/${s.number}`} className="flex items-center gap-3 px-3 py-2 text-sm hover:bg-subtle">
                <span className={clsx("w-8 text-right font-semibold tabular-nums", s.score > 0 ? "text-accent" : s.score < 0 ? "text-danger" : "text-muted")}>{s.score}</span>
                <span className="min-w-0 flex-1 truncate">
                  <span className="mr-1 text-muted">#{s.number}</span>
                  {s.title}
                </span>
                <StatusBadge status={s.status} />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function SourceNotes({ slug, idea }: { slug: string; idea: IdeaDetail }) {
  return (
    <section className="border-t border-line pt-6">
      <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-fg">
        <StickyNote size={15} className="text-muted" /> From brainstorm
      </h2>
      <ul className="grid gap-2 sm:grid-cols-2">
        {idea.source_notes.map((n) => (
          <li key={n.note_id}>
            <Link to={`/p/${slug}/boards/${n.board_id}?note=${n.note_id}`} className="note-card note-yellow block rounded-md p-2.5 text-sm hover:shadow-sm">
              <span className="line-clamp-3 whitespace-pre-wrap">{n.text}</span>
              <span className="mt-1 flex justify-between text-xs opacity-70">
                <span className="truncate">{n.board_title}</span>
                {n.votes > 0 && <span>{n.votes} votes</span>}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

function DeleteIdeaModal({ slug, idea, open, onClose }: { slug: string; idea: IdeaDetail; open: boolean; onClose: () => void }) {
  const del = useDeleteIdea(slug);
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onClose={onClose}
      size="sm"
      title={`Delete idea #${idea.number}?`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(String(idea.number), { onSuccess: () => navigate(`/p/${slug}/ideas`) })}>
            Delete
          </Button>
        </>
      }
    >
      <p className="text-sm text-muted">
        “{idea.title}” and its votes will be removed. {idea.sub_ideas.length > 0 && "Its sub-ideas stay and become top-level ideas. "}
        Usually it is better to set the status to <strong>Rejected</strong> or <strong>Parked</strong>, so the team remembers it was tried.
      </p>
      {del.error && <ErrorBox className="mt-3" error={errorMessage(del.error)} />}
    </Modal>
  );
}
