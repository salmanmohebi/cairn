import { FileText, MessageSquare, Plus, Search } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DOC_KINDS, useCreateDoc, useDocs, type DocKind } from "@/api/docs";
import { actorName, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, TimeAgo } from "@/components";
import { TemplatePicker, type DocTemplatePick } from "@/components/slots/TemplatePicker";
import { KIND_LABELS, KindBadge } from "./shared";

const SORTS = [
  { value: "updated", label: "Recently edited" },
  { value: "title", label: "Title A–Z" },
  { value: "created", label: "Newest" },
];

export default function DocsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [sort, setSort] = useState("updated");
  const [creating, setCreating] = useState(false);
  const query = useDeferredValue(q.trim());
  const { data, isLoading, error } = useDocs(slug, { q: query || undefined, kind: kind || undefined, sort });
  const filtered = !!query || !!kind;
  const createDoc = useCreateDoc(slug);
  const navigate = useNavigate();
  // v2 doc templates (module O): create the doc from the picked template, then edit it
  const fromTemplate = (t: DocTemplatePick) =>
    createDoc.mutate(
      { title: t.title, body: t.body, kind: DOC_KINDS.includes(t.kind as DocKind) ? (t.kind as DocKind) : undefined },
      { onSuccess: (doc) => navigate(`/p/${slug}/docs/${doc.id}?tab=edit`) },
    );

  return (
    <div>
      <PageHeader
        title="Docs"
        description={
          <>
            Notes, reports and paper drafts. Link any doc with <code className="rounded bg-subtle px-1 text-xs">[[Title]]</code>, or other things with{" "}
            <code className="rounded bg-subtle px-1 text-xs">[[issue:12]]</code>.
          </>
        }
        actions={
          canWrite && (
            <>
              <TemplatePicker projectSlug={slug} onPick={fromTemplate} />
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                New doc
              </Button>
            </>
          )
        }
      />
      {createDoc.error ? <ErrorBox error={createDoc.error} className="mb-4" /> : null}

      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search docs" aria-label="Search docs" className="h-9 pl-9" />
        </div>
        <div className="flex gap-2">
          <Select
            aria-label="Kind"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            options={[{ value: "", label: "All kinds" }, ...DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))]}
            wrapperClassName="flex-1 sm:w-36"
          />
          <Select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)} options={SORTS} wrapperClassName="flex-1 sm:w-44" />
        </div>
      </div>

      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner label="Loading docs" />
        </div>
      ) : !data || data.items.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No docs match">
            Try other words or another kind.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<FileText />}
            title="No docs yet"
            action={
              canWrite && (
                <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                  Write the first doc
                </Button>
              )
            }
          >
            Docs hold the longer writing of the project: plans, method notes, reports, paper drafts and rebuttals. Everyone can comment on selected text.
          </EmptyState>
        )
      ) : (
        <>
          <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
            {data.items.map((d) => (
              <li key={d.id}>
                <Link to={`/p/${slug}/docs/${d.id}`} className="group flex gap-3 px-4 py-3.5 hover:bg-subtle/60">
                  <FileText size={18} className="mt-0.5 shrink-0 text-muted group-hover:text-accent" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-medium text-fg group-hover:text-accent">{d.title}</span>
                      <KindBadge kind={d.kind} />
                      {d.open_comments > 0 && (
                        <span className="inline-flex items-center gap-1 text-xs text-muted" title={`${d.open_comments} open comment threads`}>
                          <MessageSquare size={12} aria-hidden /> {d.open_comments}
                        </span>
                      )}
                    </div>
                    {d.excerpt && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{d.excerpt}</p>}
                    <p className="mt-1 text-xs text-muted">
                      v{d.version} · edited <TimeAgo date={d.updated_at} />
                      {d.last_edited_by && <> by {actorName(d.last_edited_by)}</>} · {d.words.toLocaleString()} words
                    </p>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          {data.total > data.items.length && <p className="mt-3 text-center text-xs text-muted">Showing {data.items.length} of {data.total} docs. Search to find more.</p>}
        </>
      )}

      <NewDocModal open={creating} onClose={() => setCreating(false)} slug={slug} />
    </div>
  );
}

export function NewDocModal({ open, onClose, slug, initialTitle = "" }: { open: boolean; onClose: () => void; slug: string; initialTitle?: string }) {
  const [title, setTitle] = useState(initialTitle);
  const [kind, setKind] = useState<DocKind>("note");
  const create = useCreateDoc(slug);
  const navigate = useNavigate();
  const submit = () => {
    if (!title.trim()) return;
    create.mutate(
      { title: title.trim(), kind },
      {
        onSuccess: (doc) => {
          onClose();
          setTitle("");
          navigate(`/p/${slug}/docs/${doc.id}?tab=edit`);
        },
      },
    );
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New doc"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={create.isPending} disabled={!title.trim()} onClick={submit}>
            Create and edit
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
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Method notes" hint="Other docs can link here with [[Title]]." autoFocus />
        <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as DocKind)} options={DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))} />
        {create.error ? <ErrorBox error={create.error} /> : null}
      </form>
    </Modal>
  );
}
