/**
 * 0.2.0 search filters (backend: src/cairn/search.py `parse_query`, the one parser for the web
 * box, GET /search, the MCP tool `search` and `cairn search`). The web app only needs to know
 * which words are filters: to show the hint and to leave them out of the highlight.
 */

/** Filter keys the server reads (and the other words it takes for them). */
const FILTER_KEYS = new Set(["type", "by", "agent", "is", "since", "until", "on", "types", "kind", "author", "from", "after", "before", "date"]);

/** Is this word a filter (`type:run`, `is:open`, `-is:open`)? */
export function isFilterWord(word: string): boolean {
  const m = /^-?([A-Za-z][\w-]*):/.exec(word);
  return !!m && FILTER_KEYS.has(m[1].toLowerCase());
}

/** The search words without the filters (for the highlight). */
export function freeWords(q: string): string {
  return q
    .split(/\s+/)
    .filter((w) => w && !isFilterWord(w))
    .join(" ");
}

/** The hint under the search box: each one adds itself to the box. A key without a value
 * ("type:") puts the cursor after it. */
export const FILTER_HINTS: { label: string; insert: string }[] = [
  { label: "type:run", insert: "type:" },
  { label: "by:me", insert: "by:me" },
  { label: "agent:name", insert: "agent:" },
  { label: "is:open", insert: "is:open" },
  { label: "is:mine", insert: "is:mine" },
  { label: "is:negative", insert: "is:negative" },
  { label: "is:checked", insert: "is:checked" },
  { label: "is:needs-check", insert: "is:needs-check" },
  { label: "is:lost", insert: "is:lost" },
  { label: "since:2026-11-01", insert: "since:" },
  { label: "on:2026-11-20", insert: "on:" },
];

/** The box text with `token` added once (with a space before it). */
export function addFilter(q: string, token: string): string {
  const words = q.trim() ? q.trim().split(/\s+/) : [];
  if (words.includes(token)) return q;
  return [...words, token].join(" ") + (token.endsWith(":") ? "" : " ");
}
