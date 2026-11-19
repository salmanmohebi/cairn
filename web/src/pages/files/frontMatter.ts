/** Split a Markdown file into its front matter (the YAML between the first two "---" lines)
 * and its body, the same way the server does (one blank line after the front matter and one
 * newline at the end are not part of the body). */
export function splitFrontMatter(text: string): { yaml: string | null; head: string; body: string } {
  const t = text.replace(/^﻿/, "").replace(/\r\n/g, "\n");
  if (!t.startsWith("---\n")) return { yaml: null, head: "", body: t };
  const m = /^(---|\.\.\.)[ \t]*$/m.exec(t.slice(4));
  if (!m) return { yaml: null, head: "", body: t };
  const yaml = t.slice(4, 4 + m.index);
  let rest = t.slice(4 + m.index + m[0].length);
  if (rest.startsWith("\n")) rest = rest.slice(1);
  if (rest.startsWith("\n")) rest = rest.slice(1);
  if (rest.endsWith("\n")) rest = rest.slice(0, -1);
  return { yaml, head: `---\n${yaml}---\n`, body: rest };
}

/** Put a new body under the same front matter (the inverse of splitFrontMatter). */
export function joinFrontMatter(head: string, body: string): string {
  if (!head) return body.endsWith("\n") || !body ? body : `${body}\n`;
  return body ? `${head}\n${body}\n` : head;
}

/** Simple "key: value" pairs of the front matter, for a small properties table. Values that
 * span several lines (lists, maps) are shown as YAML text. */
export function properties(yaml: string): { key: string; value: string }[] {
  const out: { key: string; value: string }[] = [];
  let cur: { key: string; value: string } | null = null;
  for (const line of yaml.split("\n")) {
    const m = /^([A-Za-z_][\w.-]*|"[^"]+"):(?:\s(.*))?$/.exec(line);
    if (m) {
      cur = { key: m[1].replace(/^"|"$/g, ""), value: (m[2] ?? "").trim() };
      out.push(cur);
    } else if (cur && line.trim()) {
      cur.value += (cur.value ? "\n" : "") + line.replace(/^ {2}/, "");
    }
  }
  return out.map((p) => ({ key: p.key, value: tidy(p.value) }));
}

/** "- a\n- b" -> "a, b"; quoted strings without quotes. */
function tidy(v: string): string {
  const lines = v.split("\n");
  if (v.startsWith("- ") && lines.every((l) => /^- [^:]*$|^- "[^"]*"$/.test(l))) return lines.map((l) => unquote(l.slice(2).trim())).join(", ");
  if (/^\[.*\]$/.test(v)) return v.slice(1, -1);
  return lines.length > 1 ? v : unquote(v);
}

function unquote(v: string): string {
  if (/^".*"$/.test(v)) {
    try {
      return JSON.parse(v) as string;
    } catch {
      return v;
    }
  }
  return v;
}

/** Keys Cairn adds for itself: shown smaller, at the end. */
export const MACHINE_KEYS = new Set(["id", "cairn_type", "created", "created_by", "by", "via", "point_links", "number", "position", "user_id"]);
