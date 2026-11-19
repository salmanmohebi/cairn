/**
 * Plain-text helpers for deck files (no Marp needed): split into slides like Marp does, move a
 * slide, read a few front matter values. Same rules as cairn/presentations.py `split_slides`.
 */

export type DeckParts = { head: string; slides: string[] };

const HR = /^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$/;
const FENCE = /^ {0,3}(`{3,}|~{3,})/;

/** Front matter block (with its --- lines) and the raw text of each slide. A slide break is a
 * thematic break outside code; `---` right under a text line is a heading underline. */
export function splitDeck(text: string): DeckParts {
  let body = text.replace(/\r\n/g, "\n");
  let head = "";
  const m = body.match(/^---\n(?:.*\n)*?(?:---|\.\.\.)[ \t]*(?:\n|$)/);
  if (m) {
    head = body.slice(0, m[0].length);
    body = body.slice(m[0].length);
  }
  const slides: string[][] = [[]];
  let fence: string | null = null;
  let prevBlank = true;
  for (const line of body.split("\n")) {
    const f = line.match(FENCE);
    if (f) {
      if (fence === null) fence = f[1][0].repeat(3);
      else if (line.trim().startsWith(fence)) fence = null;
    }
    if (fence === null && !f && HR.test(line) && (prevBlank || !line.trimStart().startsWith("-"))) {
      slides.push([]);
      prevBlank = true;
      continue;
    }
    slides[slides.length - 1].push(line);
    prevBlank = !line.trim();
  }
  return { head, slides: slides.map((s) => s.join("\n")) };
}

/** The non-empty slides (what Marp shows), with their index in `splitDeck().slides`. */
export function realSlides(parts: DeckParts): { text: string; raw: number }[] {
  return parts.slides.map((text, raw) => ({ text, raw })).filter((s) => s.text.trim() !== "");
}

/** Join slides back with `---` lines and blank lines around them. */
export function joinDeck(head: string, slides: string[]): string {
  const chunks = slides.map((s) => s.replace(/^\n+|\n+$/g, "")).filter((s) => s.trim() !== "");
  return (head ? head.replace(/\n*$/, "\n") + "\n" : "") + chunks.join("\n\n---\n\n") + "\n";
}

/** Move slide `from` to position `to` (indexes of the non-empty slides). */
export function moveSlide(text: string, from: number, to: number): string {
  const parts = splitDeck(text);
  const real = realSlides(parts).map((s) => s.text);
  if (from < 0 || from >= real.length || to < 0 || to >= real.length || from === to) return text;
  const [it] = real.splice(from, 1);
  real.splice(to, 0, it);
  return joinDeck(parts.head, real);
}

/** Remove one slide (index of the non-empty slides). */
export function removeSlide(text: string, index: number): string {
  const parts = splitDeck(text);
  const real = realSlides(parts).map((s) => s.text);
  if (index < 0 || index >= real.length) return text;
  real.splice(index, 1);
  return joinDeck(parts.head, real);
}

/** Copy a slide right after itself. */
export function duplicateSlide(text: string, index: number): string {
  const parts = splitDeck(text);
  const real = realSlides(parts).map((s) => s.text);
  if (index < 0 || index >= real.length) return text;
  real.splice(index + 1, 0, real[index]);
  return joinDeck(parts.head, real);
}

/** The first slide whose text differs between two versions (to follow typing in the editor). */
export function changedSlide(before: string, after: string): number | null {
  const a = realSlides(splitDeck(before)).map((s) => s.text.trim());
  const b = realSlides(splitDeck(after)).map((s) => s.text.trim());
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) if (a[i] !== b[i]) return Math.min(i, Math.max(0, b.length - 1));
  return null;
}

/** A simple front matter value (title, duration, size, theme, status ...). */
export function frontValue(text: string, key: string): string | null {
  const m = text.replace(/\r\n/g, "\n").match(/^---\n([\s\S]*?)\n(?:---|\.\.\.)/);
  if (!m) return null;
  const line = m[1].match(new RegExp(`^${key}:[ \\t]*(.*)$`, "m"));
  if (!line) return null;
  const v = line[1].replace(/\s+#.*$/, "").trim();
  return v.replace(/^["']|["']$/g, "") || null;
}

/** The deck title (front matter `title`, else the first # heading, else the fallback). */
export function deckTitle(text: string, fallback: string): string {
  const t = frontValue(text, "title");
  if (t) return t;
  const h = text.match(/^#\s+(.+)$/m);
  return h ? h[1].trim() : fallback;
}

/** Speaker notes of a raw slide: HTML comments that are not Marp directives. */
export function notesOfSlide(slide: string): string {
  const out: string[] = [];
  for (const m of slide.matchAll(/<!--([\s\S]*?)-->/g)) {
    const t = m[1].trim();
    if (t && !/^_?[a-zA-Z]+:\s*\S+\s*$/.test(t)) out.push(t.replace(/^notes?:\s*/i, ""));
  }
  return out.join("\n\n");
}

/** Replace the speaker notes of a slide (the plain HTML comments) with `notes`. */
export function setNotes(text: string, index: number, notes: string): string {
  const parts = splitDeck(text);
  const real = realSlides(parts).map((s) => s.text);
  if (index < 0 || index >= real.length) return text;
  let s = real[index].replace(/\n*<!--([\s\S]*?)-->/g, (m, inner: string) => {
    const t = inner.trim();
    return t && /^_?[a-zA-Z]+:\s*\S+\s*$/.test(t) ? m : "";
  });
  s = s.replace(/\n+$/, "");
  if (notes.trim()) s += `\n\n<!--\n${notes.trim().replace(/-->/g, "-- >")}\n-->`;
  real[index] = s;
  return joinDeck(parts.head, real);
}
