import clsx from "clsx";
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
const TYPED = /^([a-z]+):(.+)$/;

/** Turn [[...]] into links with the cairn: scheme, outside fenced code blocks. */
function linkify(md: string): string {
  return md
    .split(/(```[\s\S]*?```)/g)
    .map((part, i) =>
      i % 2 === 1
        ? part
        : part.replace(WIKILINK, (_m, target: string, label?: string) => {
            const t = target.trim();
            const m = TYPED.exec(t);
            const href = m ? `cairn:${m[1]}/${encodeURIComponent(m[2].trim())}` : `cairn:doc/${encodeURIComponent(t)}`;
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
  const components: Components = {
    a({ href, children: kids }) {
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
  };
  return (
    <div className={clsx("prose prose-cairn max-w-none dark:prose-invert", compact ? "prose-sm" : "prose-sm sm:prose-base", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml urlTransform={urlTransform} components={components}>
        {projectSlug ? linkify(text) : text}
      </ReactMarkdown>
    </div>
  );
}
