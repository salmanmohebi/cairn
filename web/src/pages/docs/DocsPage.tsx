import { Plus } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { fetchDocTemplate, useDocTemplates } from "@/api/extras";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DOC_KINDS, useCreateDoc, useDocs, type DocKind } from "@/api/docs";
import { actorName, Button, ErrorBox, Input, Modal, PageHeader, Select, Spinner, TimeAgo } from "@/components";
import { LiteEmpty, LiteLink, LiteList, LiteRow, LiteSearch } from "@/layout/LiteParts";
import { KIND_LABELS } from "./shared";

/** Docs: one list, a search box and a small "All files" link (every file of the project folder). */
export default function DocsPage() {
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
        description="Plans, method notes, reports and paper drafts. Select text in a doc to add a comment."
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
        <LiteEmpty>{q ? "No docs match." : "No docs yet. Docs hold the longer writing of the project; the team can add comments next to any part."}</LiteEmpty>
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
                        {d.open_comments} open {d.open_comments === 1 ? "comment" : "comments"}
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

/** Link syntax as plain words in a preview: [[a|label]] -> label, [[dataset:era5]] -> era5 (B4). */
export function plainLinks(text: string): string {
  return text.replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, "$2").replace(/\[\[(?:[a-z_]+:)?([^\]]+)\]\]/g, "$1");
}

/** A new doc: a title, its kind and, if you like, a template to start from. */
export function NewDocModal({ open, onClose, slug, initialTitle = "" }: { open: boolean; onClose: () => void; slug: string; initialTitle?: string }) {
  const [title, setTitle] = useState(initialTitle);
  const [kind, setKind] = useState<DocKind>("note");
  const [template, setTemplate] = useState("");
  const [loading, setLoading] = useState(false);
  const [templateError, setTemplateError] = useState<unknown>(null);
  const templates = useDocTemplates(open);
  const create = useCreateDoc(slug);
  const navigate = useNavigate();
  const submit = async () => {
    if (!title.trim()) return;
    let body: string | undefined;
    let docKind = kind;
    if (template) {
      setLoading(true);
      setTemplateError(null);
      try {
        const t = await fetchDocTemplate(template, slug);
        body = t.body ?? "";
        if (DOC_KINDS.includes(t.kind as DocKind)) docKind = t.kind as DocKind;
      } catch (e) {
        setTemplateError(e);
        return;
      } finally {
        setLoading(false);
      }
    }
    create.mutate(
      { title: title.trim(), kind: docKind, body },
      {
        onSuccess: (doc) => {
          onClose();
          setTitle("");
          setTemplate("");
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
          <Button variant="primary" loading={create.isPending || loading} disabled={!title.trim()} onClick={() => void submit()}>
            Create and edit
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Method notes" hint="Other pages can link to it by its title." autoFocus />
        <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as DocKind)} options={DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))} />
        <Select
          label="Start from"
          value={template}
          onChange={(e) => setTemplate(e.target.value)}
          options={[{ value: "", label: "An empty doc" }, ...(templates.data ?? []).map((t) => ({ value: t.id, label: `Template: ${t.title}` }))]}
        />
        <ErrorBox error={templateError ?? create.error} />
      </form>
    </Modal>
  );
}
