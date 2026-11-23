import { FileText, MessageSquare, Plus, Search } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DOC_KINDS, useCreateDoc, useDocs, type DocKind } from "@/api/docs";
import { actorName, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, TimeAgo } from "@/components";
import { TemplatePicker, type DocTemplatePick } from "@/components/slots/TemplatePicker";
import { FilterBar } from "@/components/FilterBar";
import { useLite } from "@/layout/lite";
import { LiteEmpty, LiteLink, LiteList, LiteRow, LiteSearch } from "@/layout/LiteParts";
import { FormattingHelp } from "./FormattingHelp";
import { KIND_LABELS, KindBadge } from "./shared";

const SORTS = [
  { value: "updated", label: "Recently edited" },
  { value: "title", label: "Title A–Z" },
  { value: "created", label: "Newest" },
];

export default function DocsPage() {
  const [lite] = useLite();
  return lite ? <LiteDocsPage /> : <FullDocsPage />;
}

/** Docs in Cairn Lite (layout/lite.ts): one list, a search box and a small "All files" link. */
function LiteDocsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const { data, isLoading, error } = useDocs(slug, { q: q || undefined, sort: "updated" });
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Docs"
        description="Plans, method notes, reports and paper drafts. Select text in a doc to add a note."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New doc
            </Button>
          )
        }
      />
      <div className="mb-4 flex items-center gap-3">
        <LiteSearch value={q} onChange={setQ} placeholder="Search docs" className="flex-1 sm:max-w-xs" />
        <LiteLink to={`/p/${slug}/files`} className="ml-auto shrink-0">
          All files
        </LiteLink>
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner label="Loading docs" />
        </div>
      ) : items.length === 0 ? (
        <LiteEmpty>{q ? "No docs match." : "No docs yet. Docs hold the longer writing of the project; the team can add notes next to any part."}</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((d) => (
            <LiteRow
              key={d.id}
              to={`/p/${slug}/docs/${d.id}`}
              title={d.title}
              sub={d.excerpt ? plainLinks(d.excerpt) : undefined}
              meta={
                <>
                  <span>{KIND_LABELS[d.kind]}</span>
                  <span aria-hidden>·</span>
                  <span>
                    edited <TimeAgo date={d.updated_at} />
                    {d.last_edited_by && <> by {actorName(d.last_edited_by)}</>}
                  </span>
                  {d.open_comments > 0 && (
                    <>
                      <span aria-hidden>·</span>
                      <span>
                        {d.open_comments} open {d.open_comments === 1 ? "note" : "notes"}
                      </span>
                    </>
                  )}
                </>
              }
            />
          ))}
        </LiteList>
      )}
      {data && data.total > items.length && <p className="mt-3 text-center text-xs text-muted">Showing {items.length} of {data.total} docs. Search to find more.</p>}
      <NewDocModal open={creating} onClose={() => setCreating(false)} slug={slug} />
    </div>
  );
}

function FullDocsPage() {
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
            Notes, reports and paper drafts. <FormattingHelp />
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

      <FilterBar
        search={{ value: q, onChange: setQ, placeholder: "Search docs", debounce: 0 }}
        filters={[{ id: "kind", label: "Kind", value: kind, onChange: setKind, anyLabel: "All kinds", options: DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] })) }]}
        sort={{ value: sort, onChange: setSort, options: SORTS }}
        onClear={() => (setQ(""), setKind(""))}
      />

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
                    {d.excerpt && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{plainLinks(d.excerpt)}</p>}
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

/** Link syntax as plain words in a preview: [[a|label]] -> label, [[dataset:era5]] -> era5 (B4). */
export function plainLinks(text: string): string {
  return text.replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, "$2").replace(/\[\[(?:[a-z_]+:)?([^\]]+)\]\]/g, "$1");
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
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Method notes" hint="Other pages can link to it by its title." autoFocus />
        <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as DocKind)} options={DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))} />
        {create.error ? <ErrorBox error={create.error} /> : null}
      </form>
    </Modal>
  );
}
