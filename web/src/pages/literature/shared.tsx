/** Shared pieces for the literature pages (module E). */
import clsx from "clsx";
import { ArrowRight, BookOpen, ExternalLink, Inbox, Radar, Search } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, NavLink, useNavigate } from "react-router";
import {
  duplicateOf,
  lookupPaper,
  PAPER_STATUS_LABELS,
  PAPER_STATUSES,
  paperLink,
  parseTags,
  useAddPaper,
  usePaperFacets,
  useSuggestPaper,
  useUpdatePaper,
  type LookupResult,
  type Paper,
  type PaperFields,
  type PaperStatus,
} from "@/api/lit";
import { Badge, Button, ErrorBox, Input, Modal, Select, Spinner, Textarea } from "@/components";

export const litPath = (slug: string, rest = "") => `/p/${slug}/literature${rest}`;

// ---------------------------------------------------------------- sub navigation

/** Papers · Suggestions · Radar tabs shown on top of every literature list page. */
export function LitNav({ slug }: { slug: string }) {
  const { data: facets } = usePaperFacets(slug);
  const items: { to: string; label: string; icon: ReactNode; count?: number; end?: boolean; highlight?: boolean }[] = [
    { to: litPath(slug), label: "Papers", icon: <BookOpen size={15} />, count: facets?.total, end: true },
    { to: litPath(slug, "/suggestions"), label: "Suggestions", icon: <Inbox size={15} />, count: facets?.pending_suggestions, highlight: !!facets?.pending_suggestions },
    { to: litPath(slug, "/radar"), label: "Radar", icon: <Radar size={15} /> },
  ];
  return (
    <nav className="mb-5 flex gap-1 overflow-x-auto border-b border-line" aria-label="Literature">
      {items.map((it) => (
        <NavLink
          key={it.to}
          to={it.to}
          end={it.end}
          className={({ isActive }) =>
            clsx(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm whitespace-nowrap transition-colors",
              isActive ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
            )
          }
        >
          {it.icon}
          {it.label}
          {it.count !== undefined && (
            <span className={clsx("rounded-full px-1.5 text-xs", it.highlight ? "bg-accent text-accent-fg" : "bg-subtle text-muted")}>{it.count}</span>
          )}
        </NavLink>
      ))}
    </nav>
  );
}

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

export function ScoreBadge({ score }: { score: number | null }) {
  if (score === null || score === undefined) return null;
  const pct = Math.round(score * 100);
  const tone = pct >= 70 ? "ok" : pct >= 40 ? "info" : "neutral";
  return (
    <Badge tone={tone} title="How well it matches (title and abstract)">
      {pct}% match
    </Badge>
  );
}

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** A few lines of text with a "Show more" toggle. */
export function Clamp({ text, lines = 3 }: { text: string; lines?: 2 | 3 | 4 }) {
  const [open, setOpen] = useState(false);
  if (!text) return null;
  const long = text.length > 280;
  return (
    <div className="text-sm text-muted">
      <p className={clsx("whitespace-pre-line", !open && long && { 2: "line-clamp-2", 3: "line-clamp-3", 4: "line-clamp-4" }[lines])}>{text}</p>
      {long && (
        <button type="button" onClick={() => setOpen((o) => !o)} className="mt-1 text-xs text-accent hover:underline">
          {open ? "Show less" : "Show more"}
        </button>
      )}
    </div>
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
  reason: string;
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
  reason: "",
};

export function formFromFields(f: Partial<PaperFields> & { tags?: string[]; status?: PaperStatus; why?: string }): PaperFormValues {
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

/** The fields of a paper. mode "paper" adds status/tags/why; "suggest" adds a reason. */
export function PaperFormFields({ value, onChange, mode, compact }: { value: PaperFormValues; onChange: (v: PaperFormValues) => void; mode: "paper" | "suggest" | "edit"; compact?: boolean }) {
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
      {!compact && <Textarea wrapperClassName="sm:col-span-6" label="Abstract" rows={4} value={value.abstract} onChange={set("abstract")} />}
      {mode !== "suggest" && (
        <>
          <Input wrapperClassName="sm:col-span-4" label="Tags" value={value.tags} onChange={set("tags")} placeholder="snow, diffusion" hint="Separate tags with commas" />
          <Select
            wrapperClassName="sm:col-span-2"
            label="Status"
            value={value.status}
            onChange={set("status")}
            options={PAPER_STATUSES.map((s) => ({ value: s, label: PAPER_STATUS_LABELS[s] }))}
          />
        </>
      )}
      {mode === "paper" && <Textarea wrapperClassName="sm:col-span-6" label="Why it matters" rows={3} value={value.why} onChange={set("why")} placeholder="Why should the team read this? Markdown works." />}
      {mode === "suggest" && <Textarea wrapperClassName="sm:col-span-6" label="Why suggest it?" rows={3} value={value.reason} onChange={set("reason")} placeholder="What is useful in it for this project?" />}
    </div>
  );
}

// ---------------------------------------------------------------- add / suggest modal

const KIND_LABEL: Record<string, string> = { arxiv: "arXiv", doi: "DOI", openreview: "OpenReview", title: "title search", url: "link", crossref: "Crossref", openalex: "OpenAlex" };

/**
 * Add a paper (mode "paper") or suggest one (mode "suggest").
 * Step 1: paste a URL / arXiv id / DOI / OpenReview link / title and we fetch the details.
 * Step 2: check and edit the form (prefilled even when the fetch failed), then save.
 */
export function AddPaperModal({ slug, open, onClose, mode = "paper" }: { slug: string; open: boolean; onClose: () => void; mode?: "paper" | "suggest" }) {
  const navigate = useNavigate();
  const [step, setStep] = useState<"find" | "form">("find");
  const [identifier, setIdentifier] = useState("");
  const [lookup, setLookup] = useState<LookupResult | null>(null);
  const [looking, setLooking] = useState(false);
  const [lookupError, setLookupError] = useState<unknown>(null);
  const [form, setForm] = useState<PaperFormValues>(emptyForm);
  const add = useAddPaper(slug);
  const suggest = useSuggestPaper(slug);
  const save = mode === "paper" ? add : suggest;

  useEffect(() => {
    if (!open) {
      setStep("find");
      setIdentifier("");
      setLookup(null);
      setLookupError(null);
      setForm(emptyForm);
      add.reset();
      suggest.reset();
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
      setForm((f) => ({ ...formFromFields(res.meta), tags: f.tags, status: f.status, why: f.why, reason: f.reason }));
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
    if (mode === "paper") {
      add.mutate(
        { ...fields, tags: parseTags(form.tags), status: form.status, why: form.why },
        {
          onSuccess: (p) => {
            onClose();
            navigate(litPath(slug, `/${p.id}`));
          },
        },
      );
    } else {
      suggest.mutate(
        { ...fields, reason: form.reason },
        {
          onSuccess: () => {
            onClose();
            navigate(litPath(slug, "/suggestions"));
          },
        },
      );
    }
  };

  const dup = duplicateOf(save.error);
  const title = mode === "paper" ? "Add a paper" : "Suggest a paper";

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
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
            <Button variant="primary" loading={save.isPending} disabled={!form.title.trim()} onClick={() => submit()}>
              {mode === "paper" ? "Add paper" : "Suggest paper"}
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
          {lookup && (
            <LookupNotice slug={slug} lookup={lookup} />
          )}
          <PaperFormFields value={form} onChange={setForm} mode={mode} />
          {dup ? (
            <div role="alert" className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
              {dup.detail}{" "}
              <Link
                className="font-medium underline"
                to={dup.existing_type === "paper" ? litPath(slug, `/${dup.existing_id}`) : litPath(slug, "/suggestions")}
                onClick={onClose}
              >
                Open it
              </Link>
            </div>
          ) : (
            <ErrorBox error={save.error} />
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
        This paper is already waiting in the{" "}
        <Link className="font-medium underline" to={litPath(slug, "/suggestions")}>
          suggestion queue
        </Link>
        .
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

// ---------------------------------------------------------------- status picker

/** Small select that changes the reading status right from the list. */
export function StatusPicker({ slug, paper, className }: { slug: string; paper: Paper; className?: string }) {
  const m = useUpdatePaper(slug, paper.id);
  return (
    <div className={clsx("flex items-center gap-2", className)}>
      {m.isPending && <Spinner size={12} />}
      <Select
        aria-label="Reading status"
        className="h-8 w-36 text-xs"
        value={paper.status}
        disabled={m.isPending}
        onChange={(e) => m.mutate({ status: e.target.value as PaperStatus })}
        options={PAPER_STATUSES.map((s) => ({ value: s, label: PAPER_STATUS_LABELS[s] }))}
      />
    </div>
  );
}
