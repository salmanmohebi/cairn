/**
 * Edits on the Markdown *source* from things seen in the *rendered* text:
 * - toggleTask: flip the n-th task-list checkbox ("- [ ]" <-> "- [x]")
 * - locateInSource / applySuggestion: find a rendered quote in the source (inline markup such as
 *   **, _, `, [](url) may sit between its characters) and replace it.
 * Same rules as the backend (src/cairn/api/comments.py, locate_quote), so the client and the
 * server agree on what a suggestion changes.
 */
export type SourceAnchor = { quote: string; prefix?: string; suffix?: string; heading_path?: string[] | null };

const TASK = /^([ \t]*(?:>[ \t]?)*(?:[-+*]|\d{1,9}[.)])[ \t]+\[)([ xX])(\])/;
const FENCE = /^ {0,3}(```|~~~)/;

/** The Markdown with the `index`-th task box set to `checked`, or null if there is no such box. */
export function toggleTask(md: string, index: number, checked: boolean): string | null {
  if (index < 0) return null;
  const lines = md.split("\n");
  let n = 0;
  let inFence = false;
  for (let i = 0; i < lines.length; i++) {
    if (FENCE.test(lines[i])) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const m = TASK.exec(lines[i]);
    if (!m) continue;
    if (n === index) {
      lines[i] = lines[i].replace(TASK, `$1${checked ? "x" : " "}$3`);
      return lines.join("\n");
    }
    n++;
  }
  return null;
}

const SKIP = String.raw`(?:[*_~\x60]|\\(?=[!-/:-@\[-\x60{-~])|\[|\]\([^)\n]*\)|\]\[[^\]\n]*\]|\])*`;
const GAP = String.raw`(?:\s|[*_~\x60>#|\[\]]|\]\([^)\n]*\)|\[[ xX]\]|(?<=\n)[ \t]*(?:[-+*]|\d{1,9}[.)])(?=[ \t])|\\)+`;
const INLINE_MARK = /\]\([^)\n]*\)|\]\[[^\]\n]*\]|[*_~`[\]]|\\(?=[!-/:-@[-`{-~])/g;
const BLOCK_MARK = /^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-+*][ \t]+(?:\[[ xX]\][ \t]+)?|\d+[.)][ \t]+)/gm;
const HEADING = /^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$/;

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function plainText(md: string): string {
  return md.replace(BLOCK_MARK, "").replace(INLINE_MARK, "");
}

const norm = (s: string) => s.split(/\s+/).filter(Boolean).join(" ");

function quotePattern(quote: string): RegExp | null {
  const words = quote.split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  const parts = words.map((w) => Array.from(w).map(escapeRe).join(SKIP));
  return new RegExp(parts.join(GAP), "g");
}

export function headingPathAt(md: string, pos: number): string[] {
  const stack: [number, string][] = [];
  let inFence = false;
  let offset = 0;
  for (const line of md.split("\n")) {
    if (offset >= pos) break;
    offset += line.length + 1;
    if (FENCE.test(line)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const m = HEADING.exec(line);
    if (m) {
      const level = m[1].length;
      while (stack.length && stack[stack.length - 1][0] >= level) stack.pop();
      stack.push([level, norm(plainText(m[2]))]);
    }
  }
  return stack.map(([, t]) => t);
}

function commonSuffix(a: string, b: string): number {
  let n = 0;
  while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++;
  return n;
}
function commonPrefix(a: string, b: string): number {
  let n = 0;
  while (n < a.length && n < b.length && a[n] === b[n]) n++;
  return n;
}

function balance(md: string, start: number, end: number): [number, number] {
  for (let k = 0; k < 4; k++) {
    let changed = false;
    let span = md.slice(start, end);
    for (const mark of ["**", "__", "~~", "`", "*", "_"]) {
      const inner = mark.length === 1 ? span.split(mark + mark).join("") : span;
      if (inner.split(mark).length % 2 === 0) {
        if (md.slice(Math.max(0, start - mark.length), start) === mark) {
          start -= mark.length;
          changed = true;
        } else if (md.slice(end, end + mark.length) === mark) {
          end += mark.length;
          changed = true;
        }
        break;
      }
    }
    span = md.slice(start, end);
    const close = span.indexOf("](");
    if (close !== -1 && !span.slice(0, close).includes("[")) {
      const lineStart = md.lastIndexOf("\n", start - 1) + 1;
      const openAt = md.lastIndexOf("[", start);
      if (openAt >= lineStart && openAt !== -1) {
        start = openAt;
        changed = true;
      }
    }
    span = md.slice(start, end);
    const lastOpen = span.lastIndexOf("[");
    if (lastOpen !== -1 && !span.slice(lastOpen).includes("]")) {
      const m = /^[^\]\n]*\]\([^)\n]*\)/.exec(md.slice(end));
      if (m) {
        end += m[0].length;
        changed = true;
      }
    }
    if (!changed) break;
  }
  return [start, end];
}

/** Where a rendered quote is in the Markdown source ([start, end)), or null. */
export function locateInSource(md: string, anchor: SourceAnchor): [number, number] | null {
  const re = quotePattern(anchor.quote ?? "");
  if (!re || !md) return null;
  const prefix = norm(anchor.prefix ?? "");
  const suffix = norm(anchor.suffix ?? "");
  const heads = anchor.heading_path?.length ? anchor.heading_path.join("\u0000") : null;
  let best: [number, number] | null = null;
  let bestScore = -1;
  for (const m of md.matchAll(re)) {
    const start = m.index ?? 0;
    const end = start + m[0].length;
    const before = norm(plainText(md.slice(Math.max(0, start - 400), start)));
    const after = norm(plainText(md.slice(end, end + 400)));
    let score = commonSuffix(before, prefix) + commonPrefix(after, suffix);
    if (heads && headingPathAt(md, start).join("\u0000") === heads) score += 100;
    if (score > bestScore) {
      best = [start, end];
      bestScore = score;
    }
  }
  return best ? balance(md, best[0], best[1]) : null;
}

/** The Markdown with the anchored quote replaced, or null when the quote is not in it. */
export function applySuggestion(md: string, anchor: SourceAnchor, replacement: string): string | null {
  const pos = locateInSource(md, anchor);
  if (!pos) return null;
  return md.slice(0, pos[0]) + replacement + md.slice(pos[1]);
}

/** sha256 hex of a text (to send base_sha256 with an accept); null when crypto.subtle is missing. */
export async function sha256Hex(text: string): Promise<string | null> {
  try {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  } catch {
    return null;
  }
}
