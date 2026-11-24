import { Check, Copy, Pencil, Trash2, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useMe, useProjectSlug } from "@/api/core";
import { duplicateOf, PAPER_STATUS_LABELS, PAPER_STATUSES, parseTags, useDeletePaper, usePaper, useUpdatePaper, type Backlink, type PaperDetail, type PaperStatus } from "@/api/lit";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { ActorBadge, Button, ButtonLink, ConfirmDialog, DocumentView, EntityPageShell, ErrorBox, Input, Modal, PageSpinner, StatusBadge, TimeAgo, typeLabel } from "@/components";
import { useConfirmPaper } from "@/pages/log/resultTrust";
import { formFromFields, fieldsFromForm, litPath, NotFoundNote, OutsideLink, PaperFormFields, TagChip, useLookupStates, type PaperFormValues } from "./shared";

/** One paper (Literature): abstract, why it matters, notes, status, tags, comments and where it is used. */
export default function PaperPage() {
  const slug = useProjectSlug();
  const { paperId = "" } = useParams();
  const canWrite = useCanWrite(slug);
  const q = usePaper(slug, paperId);

  if (q.isLoading) return <PageSpinner />;
  if (q.error || !q.data) {
    const notFound = q.error instanceof ApiError && q.error.status === 404;
    return (
      <div className="space-y-4">
        <ErrorBox error={q.error ?? "Paper not found"} title={notFound ? "This paper does not exist (or was removed)" : undefined} />
        <ButtonLink to={litPath(slug)}>Back to literature</ButtonLink>
      </div>
    );
  }
  return <PaperView slug={slug} p={q.data} canWrite={canWrite} />;
}

function PaperView({ slug, p, canWrite }: { slug: string; p: PaperDetail; canWrite: boolean }) {
  const navigate = useNavigate();
  const del = useDeletePaper(slug);
  const [editOpen, setEditOpen] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const properties = usePaperProperties(slug, p, canWrite);
  // an agent's paper the lookup did not find waits until a person confirms it exists
  const lookup = useLookupStates(slug, [p.id])[p.id];
  const { data: me } = useMe();
  const confirm = useConfirmPaper(slug);
  const isPerson = !!me?.user && !me.agent;

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="paper"
      targetId={p.id}
      title={p.title}
      breadcrumbs={[{ label: "Literature", to: litPath(slug) }, { label: "Paper" }]}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-x-2">
          {p.authors.length > 0 && <span>{p.authors.join(", ")}</span>}
          <OutsideLink fields={p} label="Open paper" />
          {lookup === "not_found" && <NotFoundNote />}
        </span>
      }
      actions={
        canWrite &&
        (lookup === "not_found" && isPerson ? (
          <Button variant="primary" icon={<Check size={15} />} loading={confirm.isPending} onClick={() => confirm.mutate(p.id)}>
            Confirm it exists
          </Button>
        ) : (
          <Button icon={<Pencil size={15} />} onClick={() => setEditOpen(true)}>
            Edit
          </Button>
        ))
      }
      moreItems={
        canWrite
          ? [
              ...(lookup === "not_found" && isPerson ? [{ label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditOpen(true) }] : []),
              { label: "Remove paper", icon: <Trash2 size={14} />, onClick: () => setConfirmRemove(true), danger: true },
            ]
          : undefined
      }
      properties={properties}
      side={<PaperTags slug={slug} p={p} canWrite={canWrite} />}
    >
      <PaperText slug={slug} p={p} canWrite={canWrite} />
      <MentionedIn p={p} />
      <EditModal slug={slug} p={p} open={editOpen} onClose={() => setEditOpen(false)} />
      <ConfirmDialog
        open={confirmRemove}
        title="Remove this paper?"
        confirmLabel="Remove"
        loading={del.isPending}
        error={del.error}
        onConfirm={() => del.mutate(p.id, { onSuccess: () => navigate(litPath(slug)) })}
        onClose={() => setConfirmRemove(false)}
      >
        “{p.title}” leaves the library. Comments and links to it stop working.
      </ConfirmDialog>
    </EntityPageShell>
  );
}

function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-muted">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** The abstract, why it matters and the reading notes in one document view: comments in the
 * margin, like every item page. The header "Edit" changes them. */
function PaperText({ slug, p, canWrite }: { slug: string; p: PaperDetail; canWrite: boolean }) {
  const m = useUpdatePaper(slug, p.id);
  const heading = (t: string) => <h2 className="mb-2 text-sm font-semibold text-muted">{t}</h2>;
  return (
    <>
      <ErrorBox error={m.error} />
      <DocumentView
        projectSlug={slug}
        markdown=""
        target={{ type: "paper", id: p.id }}
        variant="plain"
        editable={canWrite}
        showEdit={false}
        sections={[
          ...(p.abstract ? [{ field: "abstract", title: heading("Abstract"), markdown: p.abstract }] : []),
          {
            field: "why",
            title: heading("Why it matters"),
            markdown: p.why,
            onEdit: (why: string) => m.mutateAsync({ why }),
            empty: <p className="text-sm text-muted">Nobody wrote yet why this paper matters for the project.</p>,
          },
          ...(p.notes.trim()
            ? [{ field: "notes", title: heading("Notes"), markdown: p.notes, onEdit: (notes: string) => m.mutateAsync({ notes }) }]
            : []),
        ]}
      />
    </>
  );
}

/** The properties of a paper: Status is the header badge, the rest show under the title or in
 * "Details" (EntityPageShell). */
function usePaperProperties(slug: string, p: PaperDetail, canWrite: boolean): PropertiesPanelProps {
  const m = useUpdatePaper(slug, p.id);
  return {
    canEdit: canWrite,
    saving: m.isPending,
    rows: [
      {
        label: "Status",
        value: <StatusBadge status={p.status} />,
        edit: { type: "select", value: p.status, options: PAPER_STATUSES.map((st) => ({ value: st, label: PAPER_STATUS_LABELS[st] })), onChange: (v) => m.mutate({ status: v as PaperStatus }) },
      },
      { label: "Year", inline: true, hidden: !p.year, value: p.year ? String(p.year) : undefined },
      { label: "Venue", inline: true, hidden: !p.venue, value: p.venue },
      {
        label: "arXiv",
        hidden: !p.arxiv_id,
        value: (
          <a className="text-accent hover:underline" href={`https://arxiv.org/abs/${p.arxiv_id}`} target="_blank" rel="noopener noreferrer nofollow">
            {p.arxiv_id}
          </a>
        ),
      },
      {
        label: "DOI",
        hidden: !p.doi,
        value: (
          <a className="text-accent hover:underline" href={`https://doi.org/${p.doi}`} target="_blank" rel="noopener noreferrer nofollow" title={p.doi}>
            {p.doi}
          </a>
        ),
      },
      {
        label: "Cite key",
        hidden: !p.citekey && !canWrite,
        value: p.citekey ? <code className="font-mono text-meta">{p.citekey}</code> : undefined,
        edit: { type: "text", value: p.citekey ?? "", placeholder: "smith2024deep", onChange: (v) => v.trim() && v.trim() !== p.citekey && m.mutate({ citekey: v.trim() }) },
      },
      {
        label: "Added",
        value: (
          <span className="inline-flex min-w-0 items-center gap-1">
            <ActorBadge actor={p.created_by} size="sm" /> <TimeAgo date={p.created_at} />
          </span>
        ),
      },
    ],
    footer: p.from_suggestion ? (
      <>
        <p>Came from a suggestion{p.from_suggestion.source === "agent" ? " by an agent" : ""}.</p>
        {p.from_suggestion.reason && <p className="text-fg/80">{p.from_suggestion.reason}</p>}
      </>
    ) : undefined,
  };
}

function PaperTags({ slug, p, canWrite }: { slug: string; p: PaperDetail; canWrite: boolean }) {
  return (
    <section aria-label="Tags" className="space-y-2">
      <h2 className="text-sm font-semibold text-muted">Tags</h2>
      <TagsEditor slug={slug} p={p} canWrite={canWrite} />
      <CopyRef id={p.id} />
    </section>
  );
}

function CopyRef({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  const ref = `[[paper:${id}]]`;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(ref);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard not allowed: the text is visible anyway */
    }
  };
  return (
    <div className="py-2 text-sm">
      <p className="mb-1 text-muted">Link it from docs, runs or meetings</p>
      <button
        type="button"
        onClick={copy}
        className="flex w-full items-center gap-2 rounded-md border border-line bg-subtle px-2 py-1 text-left font-mono text-xs text-fg hover:border-accent/50"
        title="Copy"
      >
        <span className="min-w-0 flex-1 truncate">{ref}</span>
        {copied ? <Check size={13} className="text-ok" /> : <Copy size={13} className="text-muted" />}
      </button>
    </div>
  );
}

function TagsEditor({ slug, p, canWrite }: { slug: string; p: PaperDetail; canWrite: boolean }) {
  const m = useUpdatePaper(slug, p.id);
  const [text, setText] = useState("");
  const addTags = () => {
    const extra = parseTags(text).filter((t) => !p.tags.includes(t));
    if (extra.length) m.mutate({ tags: [...p.tags, ...extra] }, { onSuccess: () => setText("") });
    else setText("");
  };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1.5">
        {p.tags.length === 0 && <span className="text-xs text-muted">No tags</span>}
        {p.tags.map((t) => (
          <span key={t} className="inline-flex items-center gap-0.5">
            <TagChip tag={t} to={litPath(slug, `?tag=${encodeURIComponent(t)}`)} />
            {canWrite && (
              <button
                type="button"
                aria-label={`Remove tag ${t}`}
                className="rounded p-0.5 text-muted hover:text-danger"
                disabled={m.isPending}
                onClick={() => m.mutate({ tags: p.tags.filter((x) => x !== t) })}
              >
                <X size={12} />
              </button>
            )}
          </span>
        ))}
      </div>
      {canWrite && (
        <form
          className="flex gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            addTags();
          }}
        >
          <Input aria-label="Add tags" className="h-8 text-xs" placeholder="Add tag" value={text} onChange={(e) => setText(e.target.value)} />
          <Button size="sm" type="submit" loading={m.isPending} disabled={!text.trim()}>
            Add
          </Button>
        </form>
      )}
      <ErrorBox error={m.error} />
    </div>
  );
}

const GROUP_ORDER = ["run", "doc", "meeting", "finding", "idea", "decision", "task", "step", "thread", "paper"];

function MentionedIn({ p }: { p: PaperDetail }) {
  const groups = new Map<string, Backlink[]>();
  for (const b of p.backlinks) {
    const list = groups.get(b.entity.type) ?? [];
    list.push(b);
    groups.set(b.entity.type, list);
  }
  const rank = (t: string) => (GROUP_ORDER.includes(t) ? GROUP_ORDER.indexOf(t) : 99);
  const types = [...groups.keys()].sort((a, b) => rank(a) - rank(b));
  return (
    <Section title="Where it is used">
      {p.backlinks.length === 0 ? (
        <p className="text-sm text-muted">
          Not linked yet. Docs, runs, meetings and results that mention this paper show up here. To mention it, copy its link in Details.
        </p>
      ) : (
        <div className="space-y-3">
          {types.map((t) => (
            <div key={t}>
              <p className="mb-1 text-xs font-medium text-muted">{typeLabel(t)}</p>
              <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
                {groups.get(t)!.map((b) => (
                  <li key={b.link_id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <Link to={b.entity.url} className="min-w-0 truncate text-fg hover:text-accent">
                      {b.entity.title}
                    </Link>
                    <span className="shrink-0 text-xs text-muted">{b.direction === "incoming" ? relLabel(b.rel) : `this paper ${b.rel.replace("_", " ")}`}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}

function relLabel(rel: string): string {
  return { mentions: "mentions it", evidence: "uses it as evidence", relates: "related", derived_from: "builds on it" }[rel] ?? rel.replace("_", " ");
}

function EditModal({ slug, p, open, onClose }: { slug: string; p: PaperDetail; open: boolean; onClose: () => void }) {
  const m = useUpdatePaper(slug, p.id);
  const [form, setForm] = useState<PaperFormValues>(() => formFromFields(p));
  useEffect(() => {
    if (open) {
      setForm(formFromFields(p));
      m.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const save = () => {
    const fields = fieldsFromForm(form);
    if (!fields.title) return;
    m.mutate({ ...fields, tags: parseTags(form.tags), status: form.status, why: form.why, notes: form.notes }, { onSuccess: onClose });
  };
  const dup = duplicateOf(m.error);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit paper"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!form.title.trim()} onClick={save}>
            Save
          </Button>
        </>
      }
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <PaperFormFields value={form} onChange={setForm} mode="edit" />
        {dup ? (
          <div role="alert" className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
            {dup.detail}{" "}
            <Link className="font-medium underline" to={litPath(slug, `/${dup.existing_id}`)} onClick={onClose}>
              Open it
            </Link>
          </div>
        ) : (
          <ErrorBox error={m.error} />
        )}
        <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
      </form>
    </Modal>
  );
}
