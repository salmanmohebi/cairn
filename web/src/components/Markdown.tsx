import clsx from "clsx";
import { useMemo } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router";
import { EntityLink } from "./EntityLink";

/**
 * Safe Markdown: GitHub flavour, no raw HTML (it is dropped), safe URLs only.
 * With `projectSlug`, wikilinks become entity links: [[issue:12]], [[dataset:era5]], [[Doc title]].
 */
export type MarkdownProps = { children: string | null | undefined; projectSlug?: string; className?: string; compact?: boolean };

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

/** Turn [[...]] into links with the cairn: scheme, and @mentions into mention chips, outside code. */
function linkify(md: string): string {
  return md
    .split(/(```[\s\S]*?```|`[^`\n]*`)/g)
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

function urlTransform(url: string): string {
  if (url.startsWith("cairn:")) return url;
  return defaultUrlTransform(url);
}

export function Markdown({ children, projectSlug, className, compact }: MarkdownProps) {
  const text = children ?? "";
  // Memoized so react-markdown does not remount every link (and refetch every EntityLink) on each render.
  const components = useMemo<Components>(() => ({
    a({ href, children: kids }) {
      if (href?.startsWith("cairn:mention/")) {
        return <span className="rounded bg-accent-soft px-1 font-medium text-accent">{kids}</span>;
      }
      if (href?.startsWith("cairn:")) {
        const [type, ...rest] = href.slice(6).split("/");
        const id = decodeURIComponent(rest.join("/"));
        if (projectSlug) return <EntityLink projectSlug={projectSlug} type={type} id={id} label={typeof kids === "string" && kids !== `${type}:${id}` ? kids : undefined} />;
        return <span className="text-muted">{kids}</span>;
      }
      if (href?.startsWith("/")) return <Link to={href}>{kids}</Link>;
      return (
        <a href={href} target="_blank" rel="noopener noreferrer nofollow">
          {kids}
        </a>
      );
    },
    img({ src, alt }) {
      return <img src={typeof src === "string" ? src : undefined} alt={alt ?? ""} loading="lazy" className="rounded-md border border-line" />;
    },
  }), [projectSlug]);
  const source = useMemo(() => (projectSlug ? linkify(text) : text), [projectSlug, text]);
  return (
    <div className={clsx("prose prose-cairn max-w-none dark:prose-invert", compact ? "prose-sm" : "prose-sm sm:prose-base", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml urlTransform={urlTransform} components={components}>
        {source}
      </ReactMarkdown>
    </div>
  );
}
