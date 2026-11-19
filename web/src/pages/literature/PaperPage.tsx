import { Check, Copy, MoreHorizontal, Pencil, Trash2, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { duplicateOf, PAPER_STATUS_LABELS, PAPER_STATUSES, parseTags, useDeletePaper, usePaper, useUpdatePaper, type Backlink, type PaperDetail, type PaperStatus } from "@/api/lit";
import { PropertiesPanel } from "@/components/PropertiesPanel";
import { ActorBadge, Button, ButtonLink, EmptyState, EntityPageShell, ErrorBox, Input, Markdown, Menu, Modal, PageSpinner, StatusBadge, Textarea, TimeAgo, typeLabel } from "@/components";
import { formFromFields, fieldsFromForm, litPath, OutsideLink, PaperFormFields, TagChip, type PaperFormValues } from "./shared";

/** One paper: abstract, why it matters, notes, status, tags, comments and where it is used. */
export default function PaperPage() {
  const slug = useProjectSlug();
  const { paperId = "" } = useParams();
  const canWrite = useCanWrite(slug);
  const navigate = useNavigate();
  const q = usePaper(slug, paperId);
  const del = useDeletePaper(slug);
  const [editOpen, setEditOpen] = useState(false);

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
  const p = q.data;
  const remove = () => {
    if (!window.confirm(`Remove “${p.title}” from the library? Comments and links to it will stop working.`)) return;
    del.mutate(p.id, { onSuccess: () => navigate(litPath(slug)) });
  };

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="paper"
      targetId={p.id}
      title={p.title}
      breadcrumbs={[{ label: "Literature", to: litPath(slug) }, { label: "Paper" }]}
      subtitle={p.authors.length ? p.authors.join(", ") : undefined}
      badges={
        <>
          <StatusBadge status={p.status} />
          {p.year && <span className="text-xs text-muted">{p.year}</span>}
          {p.venue && <span className="text-xs text-muted">· {p.venue}</span>}
        </>
      }
      actions={
        <>
          <OutsideLink fields={p} label="Open paper" className="text-sm" />
          {canWrite && (
            <>
              <Button icon={<Pencil size={15} />} onClick={() => setEditOpen(true)}>
                Edit
              </Button>
              <Menu
                label="More actions"
                trigger={
                  <span className="inline-flex h-9 w-9 items-center justify-center rounded-control border border-line bg-surface text-muted hover:bg-subtle hover:text-fg">
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={[{ label: "Remove paper", icon: <Trash2 size={14} />, onClick: remove, danger: true }]}
              />
            </>
          )}
        </>
      }
      side={<SideFacts slug={slug} p={p} canWrite={canWrite} />}
    >
      <ErrorBox error={del.error} />
      {p.abstract ? (
        <Section title="Abstract">
          <p className="text-sm leading-relaxed whitespace-pre-line text-fg/90">{p.abstract}</p>
        </Section>
      ) : null}
      <MarkdownField
        slug={slug}
        p={p}
        field="why"
        title="Why it matters"
        canWrite={canWrite}
        empty="Nobody wrote yet why this paper matters for the project."
        placeholder="Why should the team read this? What do we use from it?"
      />
      <MarkdownField slug={slug} p={p} field="notes" title="Notes" canWrite={canWrite} empty="No notes yet." placeholder="Reading notes. Markdown works." rows={10} />
      <MentionedIn p={p} />
      <EditModal slug={slug} p={p} open={editOpen} onClose={() => setEditOpen(false)} />
    </EntityPageShell>
  );
}

function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold tracking-wide text-muted uppercase">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

function MarkdownField({
  slug,
  p,
  field,
  title,
  canWrite,
  empty,
  placeholder,
  rows = 5,
}: {
  slug: string;
  p: PaperDetail;
  field: "why" | "notes";
  title: string;
  canWrite: boolean;
  empty: string;
  placeholder: string;
  rows?: number;
}) {
  const m = useUpdatePaper(slug, p.id);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(p[field]);
  useEffect(() => {
    if (!editing) setText(p[field]);
  }, [p, field, editing]);
  const save = () => m.mutate({ [field]: text }, { onSuccess: () => setEditing(false) });
  return (
    <Section
      title={title}
      actions={
        canWrite &&
        !editing && (
          <Button size="sm" variant="ghost" icon={<Pencil size={13} />} onClick={() => setEditing(true)}>
            {p[field] ? "Edit" : "Write"}
          </Button>
        )
      }
    >
      {editing ? (
        <div className="space-y-2">
          <Textarea
            aria-label={title}
            rows={rows}
            value={text}
            autoFocus
            placeholder={placeholder}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
              if (e.key === "Escape") setEditing(false);
            }}
          />
          <ErrorBox error={m.error} />
          <div className="flex items-center justify-end gap-2">
            <span className="mr-auto text-xs text-muted">Markdown. Ctrl/⌘ + Enter saves.</span>
            <Button size="sm" variant="ghost" icon={<X size={13} />} onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" icon={<Check size={13} />} loading={m.isPending} onClick={save}>
              Save
            </Button>
          </div>
        </div>
      ) : p[field] ? (
        <div className="rounded-lg border border-line bg-surface px-4 py-3">
          <Markdown projectSlug={slug}>{p[field]}</Markdown>
        </div>
      ) : (
        <p className="text-sm text-muted">{empty}</p>
      )}
    </Section>
  );
}

function SideFacts({ slug, p, canWrite }: { slug: string; p: PaperDetail; canWrite: boolean }) {
  const m = useUpdatePaper(slug, p.id);
  return (
    <>
      <PropertiesPanel
        title="Paper properties"
        canEdit={canWrite}
        saving={m.isPending}
        rows={[
          {
            label: "Status",
            value: <StatusBadge status={p.status} />,
            edit: { type: "select", value: p.status, options: PAPER_STATUSES.map((st) => ({ value: st, label: PAPER_STATUS_LABELS[st] })), onChange: (v) => m.mutate({ status: v as PaperStatus }) },
          },
          { label: "Year", hidden: !p.year, value: p.year ? String(p.year) : undefined },
          { label: "Venue", hidden: !p.venue, value: p.venue },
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
        ]}
        footer={
          p.from_suggestion && (
            <>
              <p>
                Came from a{" "}
                <Link className="text-accent hover:underline" to={litPath(slug, "/suggestions?status=accepted")}>
                  {p.from_suggestion.source === "radar" ? "radar" : p.from_suggestion.source === "agent" ? "agent" : ""} suggestion
                </Link>
              </p>
              {p.from_suggestion.reason && <p className="text-fg/80">{p.from_suggestion.reason}</p>}
            </>
          )
        }
      />
      {m.error && <ErrorBox error={m.error} />}
      <section aria-label="Tags" className="space-y-2">
        <h2 className="text-meta font-semibold tracking-wide text-muted uppercase">Tags</h2>
        <TagsEditor slug={slug} p={p} canWrite={canWrite} />
        <CopyRef id={p.id} />
      </section>
    </>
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
        <EmptyState className="py-8" title="Not linked yet">
          Runs, docs, meetings and results that mention this paper show up here. Write <code className="rounded bg-subtle px-1">[[paper:{p.id}]]</code> in a doc, or add a link on the right.
        </EmptyState>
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
    m.mutate({ ...fields, tags: parseTags(form.tags), status: form.status }, { onSuccess: onClose });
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
