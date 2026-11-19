/**
 * Download a deck as an editable PowerPoint file (.pptx), made in the browser with pptxgenjs
 * (loaded only when someone clicks the button). Each slide becomes native text, bullets, a table
 * and an image, with the speaker notes. Custom CSS is not copied: for an exact copy use
 * `npx @marp-team/marp-cli deck.md --pptx`.
 */
import { notesOfSlide, realSlides, splitDeck } from "./deckText";
import { prepareMarkdown, type ImageMap } from "./marp";

type Part = { kind: "title"; text: string; level: number } | { kind: "bullets"; items: { text: string; indent: number }[] } | { kind: "text"; text: string } | { kind: "table"; rows: string[][] } | { kind: "image"; src: string; alt: string };

function plain(md: string): string {
  return md
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/(?<![*\w])\*([^*]+)\*(?!\w)/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/<[^>]+>/g, "")
    .replace(/\\\|/g, "|")
    .trim();
}

/** Split one slide's Markdown into simple parts. */
function parse(slide: string): { parts: Part[]; lead: boolean } {
  const lead = /<!--\s*_?class:\s*[^>]*\blead\b/.test(slide);
  const lines = slide
    .replace(/<!--[\s\S]*?-->/g, "")
    .split("\n")
    .filter((l) => !/^\[\/\/\]: # \(/.test(l));
  const parts: Part[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      parts.push({ kind: "title", text: plain(h[2]), level: h[1].length });
      i++;
      continue;
    }
    if (/^\s*\|/.test(line)) {
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) {
        const cells = lines[i]
          .trim()
          .replace(/^\||\|$/g, "")
          .split(/(?<!\\)\|/)
          .map((c) => plain(c));
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c) || c === "")) rows.push(cells);
        i++;
      }
      if (rows.length) parts.push({ kind: "table", rows });
      continue;
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
      const items: { text: string; indent: number }[] = [];
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
        const m = lines[i].match(/^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$/);
        if (m) items.push({ text: plain(m[2]), indent: Math.min(3, Math.floor(m[1].length / 2)) });
        i++;
      }
      parts.push({ kind: "bullets", items });
      continue;
    }
    for (const im of line.matchAll(/!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?[^)]*\)/g)) parts.push({ kind: "image", src: im[2], alt: im[1] });
    const t = plain(line);
    if (t) {
      const last = parts[parts.length - 1];
      if (last && last.kind === "text") last.text += " " + t;
      else parts.push({ kind: "text", text: t });
    }
    i++;
  }
  return { parts, lead };
}

async function dataUrl(src: string): Promise<{ data: string; w: number; h: number } | null> {
  if (!src.startsWith("/api/") && !src.startsWith("data:")) return null; // never fetch other sites
  try {
    const res = await fetch(src, { credentials: "same-origin" });
    if (!res.ok) return null;
    const blob = await res.blob();
    if (!blob.type.startsWith("image/")) return null;
    const data = await new Promise<string>((ok, fail) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result));
      r.onerror = () => fail(r.error);
      r.readAsDataURL(blob);
    });
    const size = await new Promise<{ w: number; h: number }>((ok) => {
      const img = new Image();
      img.onload = () => ok({ w: img.naturalWidth || 4, h: img.naturalHeight || 3 });
      img.onerror = () => ok({ w: 4, h: 3 });
      img.src = data;
    });
    return { data, ...size };
  } catch {
    return null;
  }
}

/** Fit (w, h) into a box, keeping the aspect ratio. */
function fit(w: number, h: number, bw: number, bh: number) {
  const s = Math.min(bw / w, bh / h);
  return { w: w * s, h: h * s };
}

export async function exportPptx(text: string, opts: { slug: string; images?: ImageMap; fileName: string; title: string }): Promise<void> {
  const { default: PptxGenJS } = await import("pptxgenjs");
  const pptx = new PptxGenJS();
  pptx.layout = "LAYOUT_WIDE"; // 13.33 x 7.5 in (16:9)
  pptx.title = opts.title;
  const W = 13.333;
  const FG = "1F1E1B";
  const MUTED = "6B6760";
  const ACCENT = "0F766E";
  const prepared = prepareMarkdown(text, { slug: opts.slug, images: opts.images });
  const slides = realSlides(splitDeck(prepared));
  const rawSlides = realSlides(splitDeck(text));
  for (let n = 0; n < slides.length; n++) {
    const { parts, lead } = parse(slides[n].text);
    const s = pptx.addSlide();
    s.background = { color: "FDFCFA" };
    const notes = notesOfSlide(rawSlides[n]?.text ?? "");
    if (notes) s.addNotes(notes);
    const title = parts.find((p) => p.kind === "title") as Extract<Part, { kind: "title" }> | undefined;
    const rest = parts.filter((p) => p !== title);
    if (lead) {
      if (title) s.addText(title.text, { x: 0.8, y: 2.3, w: W - 1.6, h: 1.4, fontSize: 40, bold: true, color: FG, align: "center" });
      const sub = rest.filter((p) => p.kind === "text" || p.kind === "title").map((p) => (p as { text: string }).text).join("\n");
      if (sub) s.addText(sub, { x: 0.8, y: 3.8, w: W - 1.6, h: 1, fontSize: 20, color: MUTED, align: "center" });
      continue;
    }
    if (title) {
      s.addText(title.text, { x: 0.6, y: 0.35, w: W - 1.2, h: 0.9, fontSize: title.level <= 1 ? 34 : 28, bold: true, color: FG });
      s.addShape(pptx.ShapeType.line, { x: 0.6, y: 1.25, w: 1.6, h: 0, line: { color: ACCENT, width: 3 } });
    }
    const image = rest.find((p) => p.kind === "image") as Extract<Part, { kind: "image" }> | undefined;
    const img = image ? await dataUrl(image.src) : null;
    const textW = img ? (W - 1.2) * 0.5 : W - 1.2;
    let y = 1.5;
    for (const p of rest) {
      if (y > 6.8) break;
      if (p.kind === "title") {
        s.addText(p.text, { x: 0.6, y, w: textW, h: 0.5, fontSize: 20, bold: true, color: FG });
        y += 0.6;
      } else if (p.kind === "text") {
        const h = Math.min(2, 0.4 + Math.ceil(p.text.length / 80) * 0.35);
        s.addText(p.text, { x: 0.6, y, w: textW, h, fontSize: 18, color: FG, valign: "top" });
        y += h + 0.1;
      } else if (p.kind === "bullets") {
        const h = Math.min(6.9 - y, 0.42 * p.items.length + 0.2);
        s.addText(
          p.items.map((it) => ({ text: it.text, options: { bullet: true, indentLevel: it.indent } })),
          { x: 0.6, y, w: textW, h, fontSize: 18, color: FG, valign: "top", paraSpaceAfter: 4 },
        );
        y += h + 0.1;
      } else if (p.kind === "table") {
        const h = Math.min(6.9 - y, 0.4 * p.rows.length);
        s.addTable(
          p.rows.map((r, ri) => r.map((c) => ({ text: c, options: ri === 0 ? { bold: true, fill: { color: "F3F1EC" } } : {} }))),
          { x: 0.6, y, w: textW, fontSize: 14, color: FG, border: { type: "solid", color: "E4E1DA", pt: 0.75 }, autoPage: false },
        );
        y += h + 0.2;
      }
    }
    if (img) {
      const box = fit(img.w, img.h, (W - 1.2) * 0.48, 5.4);
      s.addImage({ data: img.data, x: W - 0.6 - box.w, y: 1.5, w: box.w, h: box.h, altText: image?.alt || undefined });
    }
  }
  await pptx.writeFile({ fileName: opts.fileName });
}
