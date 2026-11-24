/** Shared pieces of the Literature pages (the papers list and one paper). */
import clsx from "clsx";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, ExternalLink, Search } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { duplicateOf, lookupPaper, PAPER_STATUS_LABELS, PAPER_STATUSES, paperLink, parseTags, useAddPaper, type LookupResult, type PaperFields, type PaperStatus } from "@/api/lit";
import { api } from "@/api/client";
import { Button, ErrorBox, Input, Modal, Select, Textarea } from "@/components";

export const litPath = (slug: string, rest = "") => `/p/${slug}/literature${rest}`;

// ---------------------------------------------------------------- small pieces

export function TagChip({ tag, active, onClick, count, to }: { tag: string; active?: boolean; onClick?: () => void; count?: number; to?: string }) {
  const cls = clsx(
    "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs whitespace-nowrap transition-colors",
    active ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface text-muted hover:border-accent/50 hover:text-fg",
  );
  const body = (
    <>
      #{tag}
      {count !== undefined && <span className="opacity-70">{count}</span>}
    </>
  );
  if (to)
    return (
      <Link to={to} className={cls}>
        {body}
      </Link>
    );
  if (onClick)
    return (
      <button type="button" onClick={onClick} className={cls} aria-pressed={active}>
        {body}
      </button>
    );
  return <span className={cls}>{body}</span>;
}

export function OutsideLink({ fields, label, className }: { fields: Pick<PaperFields, "url" | "arxiv_id" | "doi">; label?: string; className?: string }) {
  const href = paperLink(fields);
  if (!href) return null;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow" className={clsx("inline-flex items-center gap-1 text-accent hover:underline", className)}>
      {label ?? "Open"}
      <ExternalLink size={13} aria-hidden />
    </a>
  );
}

// ---------------------------------------------------------------- paper form

export type PaperFormValues = {
  title: string;
  authors: string;
  year: string;
  venue: string;
  url: string;
  arxiv_id: string;
  doi: string;
  abstract: string;
  tags: string;
  status: PaperStatus;
  why: string;
  notes: string;
};

export const emptyForm: PaperFormValues = {
  title: "",
  authors: "",
  year: "",
  venue: "",
  url: "",
  arxiv_id: "",
  doi: "",
  abstract: "",
  tags: "",
  status: "to_read",
  why: "",
  notes: "",
};

export function formFromFields(f: Partial<PaperFields> & { tags?: string[]; status?: PaperStatus; why?: string; notes?: string }): PaperFormValues {
  return {
    ...emptyForm,
    title: f.title ?? "",
    authors: (f.authors ?? []).join("; "),
    year: f.year ? String(f.year) : "",
    venue: f.venue ?? "",
    url: f.url ?? "",
    arxiv_id: f.arxiv_id ?? "",
    doi: f.doi ?? "",
    abstract: f.abstract ?? "",
    tags: (f.tags ?? []).join(", "),
    status: f.status ?? "to_read",
    why: f.why ?? "",
    notes: f.notes ?? "",
  };
}

export function fieldsFromForm(v: PaperFormValues) {
  const year = parseInt(v.year, 10);
  return {
    title: v.title.trim(),
    authors: v.authors
      .split(v.authors.includes(";") ? ";" : ",")
      .map((a) => a.trim())
      .filter(Boolean),
    year: Number.isFinite(year) ? year : null,
    venue: v.venue.trim(),
    url: v.url.trim(),
    arxiv_id: v.arxiv_id.trim(),
    doi: v.doi.trim(),
    abstract: v.abstract.trim(),
  };
}

/** The fields of a paper. mode "edit" also has the reading notes. */
export function PaperFormFields({ value, onChange, mode }: { value: PaperFormValues; onChange: (v: PaperFormValues) => void; mode: "paper" | "edit" }) {
  const set = (k: keyof PaperFormValues) => (e: { target: { value: string } }) => onChange({ ...value, [k]: e.target.value });
  return (
    <div className="grid gap-3 sm:grid-cols-6">
      <Input wrapperClassName="sm:col-span-6" label="Title" required value={value.title} onChange={set("title")} placeholder="Paper title" />
      <Input wrapperClassName="sm:col-span-4" label="Authors" value={value.authors} onChange={set("authors")} placeholder="Ada Example; Ben Sample" hint="Separate names with ; or ," />
      <Input wrapperClassName="sm:col-span-2" label="Year" inputMode="numeric" value={value.year} onChange={set("year")} placeholder="2024" />
      <Input wrapperClassName="sm:col-span-3" label="Venue" value={value.venue} onChange={set("venue")} placeholder="Journal or conference" />
      <Input wrapperClassName="sm:col-span-3" label="Link" type="url" value={value.url} onChange={set("url")} placeholder="https://…" />
      <Input wrapperClassName="sm:col-span-3" label="arXiv id" value={value.arxiv_id} onChange={set("arxiv_id")} placeholder="2401.01234" />
      <Input wrapperClassName="sm:col-span-3" label="DOI" value={value.doi} onChange={set("doi")} placeholder="10.1000/xyz" />
      <Textarea wrapperClassName="sm:col-span-6" label="Abstract" rows={4} value={value.abstract} onChange={set("abstract")} />
      <Input wrapperClassName="sm:col-span-4" label="Tags" value={value.tags} onChange={set("tags")} placeholder="snow, diffusion" hint="Separate tags with commas" />
      <Select
        wrapperClassName="sm:col-span-2"
        label="Status"
        value={value.status}
        onChange={set("status")}
        options={PAPER_STATUSES.map((s) => ({ value: s, label: PAPER_STATUS_LABELS[s] }))}
      />
      <Textarea wrapperClassName="sm:col-span-6" label="Why it matters" rows={3} value={value.why} onChange={set("why")} placeholder="Why should the team read this? Markdown works." />
      {mode === "edit" && <Textarea wrapperClassName="sm:col-span-6" label="Notes" rows={6} value={value.notes} onChange={set("notes")} placeholder="Reading notes. Markdown works." />}
    </div>
  );
}

// ---------------------------------------------------------------- add modal

const KIND_LABEL: Record<string, string> = { arxiv: "arXiv", doi: "DOI", openreview: "OpenReview", title: "title search", url: "link", crossref: "Crossref", openalex: "OpenAlex" };

/**
 * Add a paper.
 * Step 1: paste a URL / arXiv id / DOI / OpenReview link / title and we fetch the details.
 * Step 2: check and edit the form (prefilled even when the fetch failed), then save.
 */
export function AddPaperModal({ slug, open, onClose }: { slug: string; open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [step, setStep] = useState<"find" | "form">("find");
  const [identifier, setIdentifier] = useState("");
  const [lookup, setLookup] = useState<LookupResult | null>(null);
  const [looking, setLooking] = useState(false);
  const [lookupError, setLookupError] = useState<unknown>(null);
  const [form, setForm] = useState<PaperFormValues>(emptyForm);
  const add = useAddPaper(slug);

  useEffect(() => {
    if (!open) {
      setStep("find");
      setIdentifier("");
      setLookup(null);
      setLookupError(null);
      setForm(emptyForm);
      add.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const find = async (e?: FormEvent) => {
    e?.preventDefault();
    const q = identifier.trim();
    if (!q) return;
    setLooking(true);
    setLookupError(null);
    try {
      const res = await lookupPaper(slug, q);
      setLookup(res);
      setForm((f) => ({ ...formFromFields(res.meta), tags: f.tags, status: f.status, why: f.why }));
      setStep("form");
    } catch (err) {
      setLookupError(err);
    } finally {
      setLooking(false);
    }
  };

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const fields = fieldsFromForm(form);
    if (!fields.title) return;
    add.mutate(
      { ...fields, tags: parseTags(form.tags), status: form.status, why: form.why },
      {
        onSuccess: (p) => {
          onClose();
          navigate(litPath(slug, `/${p.id}`));
        },
      },
    );
  };

  const dup = duplicateOf(add.error);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Add a paper"
      size="lg"
      footer={
        step === "find" ? (
          <>
            <Button variant="ghost" onClick={() => setStep("form")}>
              Fill in by hand
            </Button>
            <Button variant="primary" icon={<Search size={15} />} loading={looking} disabled={!identifier.trim()} onClick={() => find()}>
              Find details
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={() => setStep("find")}>
              Back
            </Button>
            <Button variant="primary" loading={add.isPending} disabled={!form.title.trim()} onClick={() => submit()}>
              Add paper
            </Button>
          </>
        )
      }
    >
      {step === "find" ? (
        <form onSubmit={find} className="space-y-3">
          <Input
            label="Link, arXiv id, DOI or title"
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
            placeholder="https://arxiv.org/abs/2401.01234  ·  10.1000/xyz  ·  openreview.net/forum?id=…"
            autoFocus
            hint="We read the details from arXiv, Crossref, OpenAlex or OpenReview. Other links: fill in by hand."
          />
          <ErrorBox error={lookupError} />
        </form>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          {lookup && <LookupNotice slug={slug} lookup={lookup} />}
          <PaperFormFields value={form} onChange={setForm} mode="paper" />
          {dup ? (
            <div role="alert" className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
              {dup.detail}{" "}
              <Link
                className="font-medium underline"
                to={dup.existing_type === "paper" ? litPath(slug, `/${dup.existing_id}`) : litPath(slug, "?show=suggested")}
                onClick={onClose}
              >
                Open it
              </Link>
            </div>
          ) : (
            <ErrorBox error={add.error} />
          )}
          <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
        </form>
      )}
    </Modal>
  );
}

function LookupNotice({ slug, lookup }: { slug: string; lookup: LookupResult }) {
  if (lookup.existing_paper_id)
    return (
      <div className="rounded-md border border-info/30 bg-info-soft px-3 py-2.5 text-sm text-info">
        This paper is already in the library.{" "}
        <Link className="inline-flex items-center gap-1 font-medium underline" to={litPath(slug, `/${lookup.existing_paper_id}`)}>
          Open it <ArrowRight size={13} />
        </Link>
      </div>
    );
  if (lookup.existing_suggestion_id)
    return (
      <div className="rounded-md border border-info/30 bg-info-soft px-3 py-2.5 text-sm text-info">
        This paper is already in the{" "}
        <Link className="font-medium underline" to={litPath(slug, "?show=suggested")}>
          suggested papers
        </Link>
        . Accept it there, or add it here.
      </div>
    );
  if (!lookup.ok)
    return (
      <div role="alert" className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
        {lookup.error || "We could not fetch the details."} Please fill in the fields below by hand.
      </div>
    );
  return (
    <div className="rounded-md border border-ok/30 bg-ok-soft px-3 py-2.5 text-sm text-ok">
      Found it via {KIND_LABEL[lookup.source] ?? lookup.source}. Check the details and save.
    </div>
  );
}

// ---------------------------------------------------------------- agent papers (Lane 2 trust)

/** found / not_found / confirmed for papers (or suggestions) an agent added; papers a person
 * added have no state. GET /papers/lookup-states. */
export function useLookupStates(slug: string, ids: string[], kind: "paper" | "suggestion" = "paper") {
  const key = [...new Set(ids)].sort();
  const { data } = useQuery({
    queryKey: ["project", slug, "lit", "lookup-states", kind, key],
    queryFn: () => api.get<Record<string, "found" | "not_found" | "confirmed">>(`/projects/${slug}/papers/lookup-states`, { ids: key.join(","), kind }),
    enabled: !!slug && key.length > 0,
    staleTime: 30_000,
  });
  return data ?? {};
}

/** "Not found: a person must confirm" for an agent's paper the lookup did not find. */
export function NotFoundNote({ className }: { className?: string }) {
  return (
    <span className={clsx("inline-flex items-center gap-1 text-meta whitespace-nowrap text-warn", className)} title="An agent added this paper and the paper indexes did not find it. A person must confirm it exists.">
      <AlertTriangle size={12} aria-hidden />
      Not found: a person must confirm
    </span>
  );
}
