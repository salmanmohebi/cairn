import "./docview/docview.css";
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import type { Element as HastElement, ElementContent, Root as HastRoot } from "hast";
import { Link2, Lock } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useReducer, useRef, type ReactNode } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components, type Options as MarkdownOptions } from "react-markdown";
import rehypeSlug from "rehype-slug";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { Link } from "react-router";
import { visit } from "unist-util-visit";
import { ApiError } from "@/api/client";
import { useEntity } from "@/api/core";
import { typeLabel } from "./EntityLink";
import { shareAttachmentUrl, shareRequest } from "./docview/api";
import { LiveCard, LiveFile, LiveRunsTable, LiveValue, liveType } from "./docview/LiveNumbers";
import { toggleTask } from "./docview/markdownSource";
import { GitHubIssueChip } from "./slots/GitHubChips";

const MermaidBlock = lazy(() => import("./docview/Mermaid"));

// ---------------------------------------------------------------- lazy plugins (PLAN A14)
// KaTeX (math) and highlight.js (code colors) are big. They load only when a text has math or a
// fenced code block with a language; until then that part shows as plain text for a moment.
type PluggableList = NonNullable<MarkdownOptions["rehypePlugins"]>;
type RehypePlugin = Extract<PluggableList[number], (...args: never[]) => unknown>;
const lazyPlugins: { katex: RehypePlugin | null; highlight: RehypePlugin | null } = { katex: null, highlight: null };
let katexLoading: Promise<unknown> | null = null;
let highlightLoading: Promise<unknown> | null = null;

function loadKatex(): Promise<unknown> {
  katexLoading ??= Promise.all([import("rehype-katex"), import("katex/dist/katex.min.css")]).then(([m]) => {
    lazyPlugins.katex = m.default as unknown as RehypePlugin;
  });
  return katexLoading;
}
function loadHighlight(): Promise<unknown> {
  highlightLoading ??= import("rehype-highlight").then((m) => {
    lazyPlugins.highlight = m.default as unknown as RehypePlugin;
  });
  return highlightLoading;
}

/** Math: "$…$" or "$$…$$" (a "$" followed later by another on the same line, or "$$"). */
const HAS_MATH = /\$\$|\$[^$\n]+\$/;
/** A fenced code block with a language ("```python"), the only kind rehype-highlight colors.
 * (```cairn-runs is a live table, not code: it does not load the highlighter.) */
const HAS_CODE = /^\s*(?:```|~~~)\s*(?!cairn-runs\b)[\w+#.-]+/m;

/** Loads the plugins a text needs and re-renders once they are there. */
function useLazyPlugins(text: string) {
  const needMath = HAS_MATH.test(text);
  const needCode = HAS_CODE.test(text);
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  const missing = (needMath && !lazyPlugins.katex) || (needCode && !lazyPlugins.highlight);
  useEffect(() => {
    if (!missing) return;
    let alive = true;
    const jobs = [needMath ? loadKatex() : null, needCode ? loadHighlight() : null].filter(Boolean);
    Promise.all(jobs).then(
      () => alive && rerender(),
      () => undefined, // offline or a failed chunk: the text stays readable without them
    );
    return () => {
      alive = false;
    };
  }, [missing, needMath, needCode]);
  return { katex: needMath ? lazyPlugins.katex : null, highlight: needCode ? lazyPlugins.highlight : null };
}

/**
 * Safe Markdown (module N owns this file): GitHub flavour, no raw HTML (it is dropped), safe URLs
 * only, KaTeX math ($…$, $$…$$; trust off), code highlighting, Mermaid diagrams (```mermaid,
 * loaded only when used, securityLevel strict), heading anchors, images from attachments
 * (![](attachment:<id>) or ![](attachments/<id>-name.png)).
 *
 * With `projectSlug`, wikilinks become entity chips: [[issue:12]], [[dataset:era5]],
 * [[gh:owner/name#12]] (GitHub issue with its state), [[Doc title]]; "@Name" becomes a mention.
 * Live numbers (D5, docview/LiveNumbers): ![[run:x]] / ![[result:3]] render a card with the
 * trust chip, [[run:x#rmse]] the value inline, ![[run:x#file:fig.png]] a file the run saved, and
 * a ```cairn-runs block a table of runs.
 * With `shareToken` (a share link, module L), refs resolve through the share API and items that
 * are not shared show as "private item" (no title leak).
 * With `onChange`, task-list checkboxes can be toggled: onChange gets the new Markdown.
 */
export type MarkdownProps = {
  children: string | null | undefined;
  projectSlug?: string;
  className?: string;
  compact?: boolean;
  /** turn on task-list toggles: called with the full new Markdown text */
  onChange?: (markdown: string) => void;
  /** render inside a share link (/s/<token>) */
  shareToken?: string;
  /** add "#" links next to headings (default: on unless compact) */
  headingAnchors?: boolean;
  /** hide the first "# heading" when its text equals this (the page already shows the title) */
  dropTitle?: string;
};

const WIKILINK = /\[\[([^\[\]\n|]+?)(?:\|([^\[\]\n]+))?\]\]/g;
const TYPED = /^([a-z_]+):(.+)$/;

/** Same aliases as the backend (src/cairn/wikilinks.py). Keys like "#12" or "D3" are resolved by the API. */
const TYPE_ALIASES: Record<string, string> = {
  result: "finding",
  results: "finding",
  discussion: "thread",
  issues: "issue",
  tasks: "task",
  decisions: "decision",
  runs: "run",
  datasets: "dataset",
  papers: "paper",
  ideas: "idea",
  docs: "doc",
  gh: "github_issue",
  chapters: "chapter",
  submissions: "submission",
  repos: "repo",
};
const KNOWN_TYPES = new Set([
  "project", "location", "dataset", "pointer", "issue", "annotation", "step", "run", "finding", "decision", "task",
  "meeting", "doc", "comment", "paper", "suggestion", "idea", "board", "note", "thread", "post", "attachment",
  "chapter", "repo", "github_issue", "submission", "review_point", "file",
]);

function normalizeType(t: string): string | null {
  const low = t.toLowerCase();
  const n = TYPE_ALIASES[low] ?? low;
  return KNOWN_TYPES.has(n) ? n : null;
}

/** "@Name" or "@First Last" (a second capitalized word), not inside emails or URLs. */
const MENTION = /(^|[^\w.@/:[])@([A-Za-z][\w.-]*[\w](?: [A-Z][\w-]*)?|[A-Za-z])/g;

/** Turn [[...]] into links with the cairn: scheme, and @mentions into mention chips, outside code and math. */
function linkify(md: string): string {
  return md
    .split(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`|\$\$[\s\S]*?\$\$|\$[^$\n]+\$)/g)
    .map((part, i) =>
      i % 2 === 1
        ? part
        : part.replace(MENTION, (_m, pre: string, name: string) => `${pre}[@${name}](cairn:mention/${encodeURIComponent(name)})`).replace(WIKILINK, (_m, target: string, label?: string) => {
            const t = target.trim();
            // Incomplete refs ("[[ ]]", "[[issue:]]") stay plain text: no lookup for them.
            if (!t || /:\s*$/.test(t)) return _m;
            const m = TYPED.exec(t);
            const type = m ? normalizeType(m[1]) : null;
            const href = m && type ? `cairn:${type}/${encodeURIComponent(m[2].trim())}` : `cairn:doc/${encodeURIComponent(t)}`;
            const text = (label ?? t).replace(/[[\]]/g, "");
            return `[${text}](${href})`;
          }),
    )
    .join("");
}

const ATTACHMENT = /^(?:attachment:|(?:\.\.\/)*attachments\/)([0-9A-Za-z]{20,32})(?:[-./][^/]*)?$/;

function urlTransform(url: string): string {
  if (url.startsWith("cairn:") || url.startsWith("attachment:")) return url;
  return defaultUrlTransform(url);
}

/** Number task-list checkboxes in document order (data-task-index), so a toggle finds its line. */
function rehypeTaskIndex() {
  return (tree: HastRoot) => {
    let i = 0;
    visit(tree, "element", (node: HastElement) => {
      if (node.tagName === "input" && node.properties?.type === "checkbox") {
        node.properties.dataTaskIndex = i++;
      }
    });
  };
}

/** Same text, ignoring case, spaces and Markdown marks (for "is this heading the title?"). */
export function sameTitle(a: string, b: string): boolean {
  const norm = (x: string) => x.replace(/[*_`#]/g, "").replace(/\s+/g, " ").trim().toLowerCase();
  return !!norm(a) && norm(a) === norm(b);
}

/** Remove the first top-level <h1> when its text equals `title` (it repeats the page title). */
function rehypeDropTitle({ title }: { title: string }) {
  return (tree: HastRoot) => {
    const i = tree.children.findIndex((n) => n.type === "element");
    const first = i >= 0 ? (tree.children[i] as HastElement) : null;
    if (first && first.tagName === "h1" && sameTitle(textOf(first), title)) tree.children.splice(i, 1);
  };
}

function textOf(node: ElementContent | HastElement | undefined): string {
  if (!node) return "";
  if (node.type === "text") return node.value;
  if (node.type === "element") return node.children.map((c) => textOf(c)).join("");
  return "";
}

const MATH_OPTIONS = { trust: false, strict: "ignore" as const, throwOnError: false, output: "htmlAndMathml" as const };
const HIGHLIGHT_OPTIONS = { detect: false, plainText: ["mermaid", "text", "txt", "plain", "math", "cairn-runs"] };

export function Markdown({ children, projectSlug, className, compact, onChange, shareToken, headingAnchors, dropTitle }: MarkdownProps) {
  const text = children ?? "";
  const textRef = useRef(text);
  textRef.current = text;
  const changeRef = useRef(onChange);
  changeRef.current = onChange;
  const editable = !!onChange;
  const anchors = headingAnchors ?? !compact;

  // Memoized so react-markdown does not remount every link (and refetch every chip) on each render.
  const components = useMemo<Components>(() => {
    const heading =
      (Tag: "h1" | "h2" | "h3" | "h4" | "h5" | "h6") =>
      ({ id, children: kids }: { id?: string; children?: ReactNode }) => (
        <Tag id={id} className="group/h scroll-mt-20">
          {kids}
          {anchors && id && (
            <a href={`#${id}`} aria-label="Link to this heading" className="docview-noprint ml-1.5 align-middle text-[0.7em] font-normal text-muted no-underline opacity-0 group-hover/h:opacity-100 focus:opacity-100">
              #
            </a>
          )}
        </Tag>
      );
    return {
      a({ href, children: kids }) {
        if (href?.startsWith("cairn:mention/")) {
          return <span className="rounded bg-accent-soft px-1 font-medium text-accent">{kids}</span>;
        }
        if (href?.startsWith("cairn:")) {
          const [type, ...rest] = href.slice(6).split("/");
          const id = decodeURIComponent(rest.join("/"));
          // D5: [[run:x#metric]] is a live value (not inside share links: no live data there)
          const live = liveType(type);
          const hash = id.indexOf("#");
          if (live && hash > 0 && projectSlug && !shareToken) {
            return <LiveValue projectSlug={projectSlug} type={live} id={id.slice(0, hash)} metric={id.slice(hash + 1)} />;
          }
          const label = typeof kids === "string" && kids !== `${type}:${id}` && kids !== id ? kids : undefined;
          if (projectSlug) return <WikiChip projectSlug={projectSlug} shareToken={shareToken} type={type} id={id} label={label} />;
          return <span className="text-muted">{kids}</span>;
        }
        if (href?.startsWith("#")) return <a href={href}>{kids}</a>;
        if (href?.startsWith("/")) return <Link to={href}>{kids}</Link>;
        return (
          <a href={href} target="_blank" rel="noopener noreferrer nofollow">
            {kids}
          </a>
        );
      },
      img({ src, alt }) {
        let url = typeof src === "string" ? src : undefined;
        // D5: ![[run:x]] / ![[result:3]] is a live card; other ![[...]] embeds show as a chip
        if (url?.startsWith("cairn:")) {
          const [type, ...rest] = url.slice(6).split("/");
          const id = decodeURIComponent(rest.join("/"));
          const live = liveType(type);
          const fileAt = id.indexOf("#file:");
          if (live === "run" && fileAt > 0 && projectSlug && !shareToken) {
            return <LiveFile projectSlug={projectSlug} id={id.slice(0, fileAt)} name={id.slice(fileAt + 6)} />;
          }
          if (live && projectSlug && !shareToken) return <LiveCard projectSlug={projectSlug} type={live} id={id.split("#")[0]} />;
          if (projectSlug) return <WikiChip projectSlug={projectSlug} shareToken={shareToken} type={type} id={id} label={alt || undefined} />;
          return <span className="text-muted">{alt}</span>;
        }
        const m = url ? ATTACHMENT.exec(url) : null;
        if (m && projectSlug) {
          url = shareToken ? shareAttachmentUrl(shareToken, m[1]) : `/api/projects/${projectSlug}/attachments/${m[1]}/download`;
        } else if (url?.startsWith("attachment:")) {
          url = undefined;
        }
        return <img src={url} alt={alt ?? ""} loading="lazy" className="rounded-md border border-line" />;
      },
      input({ node, type, checked, disabled: _disabled, ...rest }) {
        if (type !== "checkbox") return <input type={type} {...rest} />;
        const index = Number((node?.properties as Record<string, unknown> | undefined)?.dataTaskIndex ?? -1);
        return (
          <input
            type="checkbox"
            checked={!!checked}
            disabled={!editable || index < 0}
            aria-label={checked ? "Done (click to mark as not done)" : "Not done (click to mark as done)"}
            className={clsx("mr-1.5 align-middle accent-[var(--c-accent)]", editable && "cursor-pointer")}
            onChange={(e) => {
              const next = toggleTask(textRef.current, index, e.target.checked);
              if (next !== null) changeRef.current?.(next);
            }}
          />
        );
      },
      pre({ node, children: kids }) {
        const code = node?.children.find((c): c is HastElement => c.type === "element" && c.tagName === "code");
        const cls = code?.properties?.className;
        const classes = Array.isArray(cls) ? cls.map(String) : typeof cls === "string" ? [cls] : [];
        if (classes.includes("language-cairn-runs") && projectSlug && !shareToken) {
          return <LiveRunsTable projectSlug={projectSlug} source={textOf(code)} />;
        }
        if (classes.includes("language-mermaid")) {
          const src = textOf(code);
          return (
            <Suspense fallback={<pre className="text-xs text-muted">Loading diagram…</pre>}>
              <MermaidBlock code={src} />
            </Suspense>
          );
        }
        return <pre>{kids}</pre>;
      },
      h1: heading("h1"),
      h2: heading("h2"),
      h3: heading("h3"),
      h4: heading("h4"),
      h5: heading("h5"),
      h6: heading("h6"),
      table({ children: kids }) {
        return (
          <div className="overflow-x-auto">
            <table>{kids}</table>
          </div>
        );
      },
    };
  }, [projectSlug, shareToken, editable, anchors]);

  const source = useMemo(() => (projectSlug ? linkify(text) : text), [projectSlug, text]);
  const lazy = useLazyPlugins(text);
  const rehypePlugins = useMemo<PluggableList>(() => {
    const list: PluggableList = [rehypeSlug];
    if (lazy.katex) list.push([lazy.katex, MATH_OPTIONS]);
    if (lazy.highlight) list.push([lazy.highlight, HIGHLIGHT_OPTIONS]);
    list.push(rehypeTaskIndex);
    if (dropTitle) list.push([rehypeDropTitle, { title: dropTitle }]);
    return list;
  }, [lazy.katex, lazy.highlight, dropTitle]);
  return (
    <div className={clsx("cairn-markdown prose prose-cairn max-w-none dark:prose-invert", compact ? "prose-sm" : "prose-sm sm:prose-base", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={rehypePlugins}
        skipHtml
        urlTransform={urlTransform}
        components={components}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}

// ---------------------------------------------------------------- wikilink chips

type SharedEntity = { type: string; id: string; title: string; url: string; status?: string | null; found?: boolean };

function useSharedEntity(token: string | undefined, type: string, id: string) {
  return useQuery({
    queryKey: ["share", token ?? "", "entity", type, id],
    queryFn: () => shareRequest<SharedEntity>(token ?? "", `/entities/${type}/${encodeURIComponent(id)}`),
    enabled: !!token && !!type && !!id,
    staleTime: 60_000,
    retry: false,
  });
}

function ChipShell({ icon, children, title, muted, to }: { icon?: ReactNode; children: ReactNode; title?: string; muted?: boolean; to?: string }) {
  const cls = clsx(
    "inline-flex max-w-full items-baseline gap-1 rounded-md border px-1.5 py-px text-[0.92em] leading-snug font-medium no-underline align-baseline",
    muted ? "border-line bg-subtle text-muted" : "border-accent/25 bg-accent-soft/60 text-accent hover:border-accent/60",
  );
  const inner = (
    <>
      {icon}
      <span className="truncate">{children}</span>
    </>
  );
  return to ? (
    <Link to={to} className={cls} title={title}>
      {inner}
    </Link>
  ) : (
    <span className={cls} title={title}>
      {inner}
    </span>
  );
}

function WikiChip({ projectSlug, shareToken, type, id, label }: { projectSlug: string; shareToken?: string; type: string; id: string; label?: string }) {
  if (shareToken) return <SharedChip token={shareToken} type={type} id={id} label={label} />;
  return <ProjectChip projectSlug={projectSlug} type={type} id={id} label={label} />;
}

function ProjectChip({ projectSlug, type, id, label }: { projectSlug: string; type: string; id: string; label?: string }) {
  // GitHub issues and PRs: module K's chip (state from its cache, or a link to GitHub)
  if (type === "github_issue") return <GitHubIssueChip projectSlug={projectSlug} ghKey={id} label={label} />;
  return <EntityChip projectSlug={projectSlug} type={type} id={id} label={label} />;
}

function EntityChip({ projectSlug, type, id, label }: { projectSlug: string; type: string; id: string; label?: string }) {
  const { data, isError } = useEntity(projectSlug, type, id);
  const typeName = typeLabel(type);
  const missing = isError || data?.found === false;
  // the resolver answers a hidden item with found=false, an empty id and the title "private item"
  // (a ref that does not exist keeps its key as the id)
  if (data && data.found === false && !data.id && data.title === "private item") {
    // P9: an item that exists but is not shared with this guest; no title, not "broken"
    return (
      <ChipShell muted icon={<Lock size={11} className="shrink-0 self-center" aria-hidden />} title="This item is not shared with you">
        private item
      </ChipShell>
    );
  }
  if (!data || missing || !data.url) {
    return (
      <span className={clsx("text-muted", missing && "line-through")} title={missing ? "Not found in this project" : undefined}>
        {label ?? (type === "doc" ? id : `${type}:${id}`)}
      </span>
    );
  }
  // an untyped [[file name]] can point to any item: use the type the API found
  const realType = data.type || type;
  const realName = typeLabel(realType);
  // "#12" alone is ambiguous (ideas, tasks, issues and questions all have numbers): "issue #12"
  const shown = label && /^#\d+$/.test(label.trim()) ? `${realName.toLowerCase()} ${label.trim()}` : label;
  if (realType === "doc") {
    return (
      <Link to={data.url} className="font-medium text-accent hover:underline" title={`${typeName}: ${data.title}`}>
        {shown ?? data.title}
      </Link>
    );
  }
  return (
    <ChipShell to={data.url} title={`${realName}: ${data.title}${data.status ? ` (${data.status})` : ""}`}>
      {shown ?? data.title}
    </ChipShell>
  );
}

function SharedChip({ token, type, id, label }: { token: string; type: string; id: string; label?: string }) {
  const { data, error, isLoading } = useSharedEntity(token, type, id);
  if (isLoading) return <span className="text-muted">{label ?? "…"}</span>;
  const hidden = (error instanceof ApiError && (error.status === 404 || error.status === 403)) || !!error || !data || data.found === false;
  if (hidden) {
    return (
      <ChipShell muted icon={<Lock size={11} className="shrink-0 self-center" aria-hidden />} title="This item is not shared with you">
        private item
      </ChipShell>
    );
  }
  return (
    <ChipShell to={data.url || undefined} icon={<Link2 size={11} className="shrink-0 self-center" aria-hidden />} title={data.title}>
      {label ?? data.title}
    </ChipShell>
  );
}
