/**
 * Marp rendering for decks (SPEC-V2 P.2; research notes "Rendering safely in React").
 *
 * - `@marp-team/marp-core` is loaded only on deck pages (dynamic import), with `html: false`
 *   (raw HTML is shown as text) and `script: false`, KaTeX for math (no MathJax), emoji as
 *   Unicode (no CDN images).
 * - The CSS is filtered: `@import` and `url()` that point outside the app are removed (no remote
 *   fonts, images or tracking). Remote images in the slides are blocked too. Fonts are local:
 *   KaTeX fonts come from the app's own KaTeX CSS.
 * - Each slide is rendered into a Shadow DOM (see MarpSlide.tsx), so slide CSS and app CSS never
 *   mix.
 * - Images in the file use paths in the project folder (`../attachments/2026-11-19-map.png`);
 *   the deck info from the API maps them to download URLs. `attachment:<id>` works too.
 */
import { useEffect, useMemo, useState } from "react";
import { shareAttachmentUrl } from "@/components/docview/api";

export type MarpSlide = { html: string; notes: string };
export type MarpDeck = {
  css: string;
  slides: MarpSlide[];
  /** width / height of a slide (16:9 = 1.777...) */
  aspect: number;
  width: number;
  height: number;
};

type MarpCtor = typeof import("@marp-team/marp-core").Marp;
type MarpInstance = InstanceType<MarpCtor>;
type BrowserFn = typeof import("@marp-team/marp-core/browser").browser;
type Engine = { marp: MarpInstance; browser: BrowserFn };

/** Cairn's slide theme: clean, 16:9, close to the app colors. `class: invert` (or `dark`) = dark slides. */
export const CAIRN_THEME = `/* @theme cairn */
@import 'default';
section {
  --c-bg: #fdfcfa; --c-fg: #1f1e1b; --c-muted: #6b6760; --c-accent: #0f766e; --c-line: #e4e1da; --c-subtle: #f3f1ec;
  background: var(--c-bg); color: var(--c-fg);
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: 30px; line-height: 1.45; padding: 64px 84px;
  justify-content: flex-start;
}
section h1, section h2, section h3 { color: var(--c-fg); font-weight: 650; letter-spacing: -0.01em; margin: 0 0 0.5em; }
section h1 { font-size: 1.9em; line-height: 1.15; }
section h2 { font-size: 1.35em; line-height: 1.2; padding-bottom: 0.25em; border-bottom: 3px solid var(--c-accent); display: inline-block; }
section h3 { font-size: 1.05em; color: var(--c-muted); }
section p, section li { color: var(--c-fg); }
section a { color: var(--c-accent); }
section strong { color: inherit; }
section em { color: var(--c-muted); }
section ul, section ol { padding-left: 1.2em; }
section li + li { margin-top: 0.2em; }
section table { border-collapse: collapse; font-size: 0.78em; margin: 0.3em 0; background: transparent; }
section table th, section table td { border: 0; border-bottom: 1px solid var(--c-line); padding: 0.32em 0.8em; background: transparent; color: var(--c-fg); text-align: left; }
section table th { background: var(--c-subtle); font-weight: 600; }
section table tr { background: transparent !important; }
section code { background: var(--c-subtle); color: var(--c-fg); border-radius: 4px; padding: 0.1em 0.3em; }
section pre { background: var(--c-subtle); border-radius: 8px; }
section pre code { background: transparent; }
section blockquote { color: var(--c-muted); border-left: 4px solid var(--c-line); padding-left: 0.8em; }
section img { max-width: 100%; }
section::after { color: var(--c-muted); font-size: 0.55em; }
header, footer { color: var(--c-muted); font-size: 0.5em; }
section.lead { justify-content: center; }
section.lead h1 { font-size: 2.3em; border: 0; }
section.lead h2 { border: 0; }
section.lead p { color: var(--c-muted); font-size: 0.9em; }
section.backup { --c-bg: #f3f1ec; }
section.dense { font-size: 22px; padding: 48px 64px; }
section.dense h2 { font-size: 1.3em; }
section.dense table { font-size: 0.85em; }
section.invert, section.dark {
  --c-bg: #1c1c1a; --c-fg: #ecebe8; --c-muted: #aaa59e; --c-accent: #5eead4; --c-line: #3a3833; --c-subtle: #262522;
}
`;

/** Extra CSS inside each shadow root (not processed by Marp). */
export const HOST_CSS = `
:host { display: block; contain: content; }
div.marpit > svg { display: block; width: 100%; height: auto; }
:host([data-dark]) div.marpit > svg > foreignObject > section[data-theme="cairn"]:not(.light) {
  --c-bg: #1c1c1a; --c-fg: #ecebe8; --c-muted: #aaa59e; --c-accent: #5eead4; --c-line: #3a3833; --c-subtle: #262522;
}
:host([data-dark]) div.marpit > svg > foreignObject > section.backup[data-theme="cairn"] { --c-bg: #232220; }
img[data-cairn-blocked] { outline: 2px dashed #b45309; min-width: 120px; min-height: 60px; }
@media print {
  /* Marp's own print CSS makes each slide 100vw x 100vh (one slide = one page). Here a slide
     fills its box instead: the print page sets the page size (one slide per page, or a handout
     with two slides on an A4 page). Same specificity as Marp's rule, and this sheet comes later. */
  div.marpit > svg[data-marpit-svg] { width: 100%; height: auto; }
}
`;

let enginePromise: Promise<Engine> | null = null;

/** Load Marp once (dynamic import: only deck pages pay for it). */
export function loadMarp(): Promise<Engine> {
  enginePromise ??= Promise.all([import("@marp-team/marp-core"), import("@marp-team/marp-core/browser"), import("katex/dist/katex.min.css")])
    .then(([core, br]) => {
      const marp = new core.Marp({
        html: false,
        script: false,
        math: { lib: "katex", katexFontPath: false },
        emoji: { shortcode: true, unicode: false },
        slug: false,
        anchor: false,
        minifyCSS: true,
      });
      marp.themeSet.add(CAIRN_THEME);
      return { marp, browser: br.browser };
    })
    .catch((err: unknown) => {
      enginePromise = null;
      throw err;
    });
  return enginePromise;
}

const ALLOWED_URL = /^(data:|blob:|\/api\/|#)/i;

/** Remove @import rules and url() values that point outside the app (remote fonts, images, tracking). */
export function safeCss(css: string): string {
  return css
    .replace(/@import\s+[^;]+;?/gi, "")
    .replace(/url\(\s*(['"]?)([^'")]*)\1\s*\)/gi, (m, _q: string, u: string) => (ALLOWED_URL.test(u.trim()) ? m : "none"));
}

/** Block remote images and backgrounds in the rendered HTML; open links in a new tab. */
export function safeHtml(html: string): string {
  return html
    .replace(/(<img\b[^>]*?\s)src="((?:[a-z][a-z0-9+.-]*:)?\/\/[^"]*)"/gi, (_m, pre: string, src: string) => `${pre}src="" data-cairn-blocked="${src.replace(/"/g, "")}"`)
    .replace(/url\((&quot;|&#39;|"|')?([^)]*?)\1\)/gi, (m, _q: string, u: string) => (ALLOWED_URL.test(u.trim()) ? m : "none"))
    .replace(/<a href="(https?:)/gi, '<a target="_blank" rel="noopener noreferrer" href="$1');
}

export type ImageMap = Record<string, string>;

/** Prepare the deck text for the app: image paths -> URLs, wikilinks -> their label. The file is never changed. */
export function prepareMarkdown(text: string, opts: { slug: string; images?: ImageMap; shareToken?: string }): string {
  const { slug, images = {}, shareToken } = opts;
  const attUrl = (id: string) => (shareToken ? shareAttachmentUrl(shareToken, id) : `/api/projects/${slug}/attachments/${id}/download`);
  let fence: string | null = null;
  return text
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => {
      const f = line.match(/^\s{0,3}(`{3,}|~{3,})/);
      if (f) {
        fence = fence === null ? f[1][0] : line.trim().startsWith(fence) ? null : fence;
        return line;
      }
      if (fence !== null) return line;
      // Cairn's marker lines are hidden in Marp only when a blank line comes before them
      if (/^\[\/\/\]: # \(cairn:[^\n]*\)\s*$/.test(line)) return "";
      return line
        .replace(/(!\[[^\]]*\]\(\s*<?)([^)\s>]+)(>?(?:\s+"[^"]*")?\s*\))/g, (m, a: string, src: string, b: string) => {
          if (images[src]) return `${a}${images[src]}${b}`;
          const att = src.match(/^attachment:([0-9A-Za-z]{10,40})$/);
          if (att && (slug || shareToken)) return `${a}${attUrl(att[1])}${b}`;
          return m;
        })
        .replace(/(?<!!)\[\[([^\]|]+)\|([^\]]+)\]\]/g, "$2")
        .replace(/(?<!!)\[\[([^\]]+)\]\]/g, (_m, t: string) => t.replace(/^[a-z_]+:/, ""));
    })
    .join("\n");
}

function notesOf(comments: string[] | undefined): string {
  return (comments ?? [])
    .map((c) => c.trim().replace(/^notes?:\s*/i, ""))
    .filter(Boolean)
    .join("\n\n");
}

/** Render a whole deck (front matter + slides) to per-slide HTML, CSS and notes. */
export function renderDeck(engine: Engine, md: string): MarpDeck {
  const r = engine.marp.render(md, { htmlAsArray: true });
  const html = r.html as string[];
  const box = html[0]?.match(/viewBox="0 0 (\d+(?:\.\d+)?) (\d+(?:\.\d+)?)"/);
  const width = box ? Number(box[1]) : 1280;
  const height = box ? Number(box[2]) : 720;
  return {
    css: safeCss(r.css),
    slides: html.map((h, i) => ({ html: safeHtml(h), notes: notesOf(r.comments[i]) })),
    aspect: width / height,
    width,
    height,
  };
}

const cache = new Map<string, MarpDeck>();

function cached(engine: Engine, md: string): MarpDeck {
  const hit = cache.get(md);
  if (hit) return hit;
  const out = renderDeck(engine, md);
  cache.set(md, out);
  if (cache.size > 12) cache.delete(cache.keys().next().value as string);
  return out;
}

export type MarpState = { deck: MarpDeck | null; loading: boolean; error: string | null };

/**
 * Render deck text with Marp. `delay` debounces re-renders while typing (150 ms in the editor).
 * Keeps the last good result while a new one is coming.
 */
export function useMarp(text: string | undefined, opts: { slug: string; images?: ImageMap; shareToken?: string; delay?: number }): MarpState {
  const { slug, images, shareToken, delay = 0 } = opts;
  const md = useMemo(() => (text === undefined ? undefined : prepareMarkdown(text, { slug, images, shareToken })), [text, slug, images, shareToken]);
  const [state, setState] = useState<MarpState>({ deck: null, loading: true, error: null });
  useEffect(() => {
    if (md === undefined) return;
    let live = true;
    const run = () =>
      loadMarp()
        .then((engine) => {
          if (!live) return;
          try {
            setState({ deck: cached(engine, md), loading: false, error: null });
          } catch (err) {
            setState((s) => ({ deck: s.deck, loading: false, error: err instanceof Error ? err.message : "The slides could not be shown." }));
          }
        })
        .catch(() => live && setState((s) => ({ deck: s.deck, loading: false, error: "The slide viewer could not be loaded. Reload the page." })));
    const t = delay > 0 ? window.setTimeout(run, delay) : (run(), 0);
    return () => {
      live = false;
      if (t) window.clearTimeout(t);
    };
  }, [md, delay]);
  return state;
}

let browserFn: BrowserFn | null = null;

/** The Marp browser helper (auto-scaling for `<!-- fit -->` headings, WebKit fixes). */
export function marpBrowser(): BrowserFn | null {
  if (browserFn) return browserFn;
  void loadMarp().then((e) => {
    browserFn = e.browser;
  });
  return null;
}

const sheets = new Map<string, CSSStyleSheet>();

/** One shared constructable style sheet per CSS text (many slides, one parse). */
export function sharedSheet(css: string): CSSStyleSheet | null {
  if (typeof CSSStyleSheet === "undefined" || !("replaceSync" in CSSStyleSheet.prototype)) return null;
  let s = sheets.get(css);
  if (!s) {
    try {
      s = new CSSStyleSheet();
      s.replaceSync(css);
    } catch {
      return null;
    }
    sheets.set(css, s);
    if (sheets.size > 8) sheets.delete(sheets.keys().next().value as string);
  }
  return s;
}
