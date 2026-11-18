/**
 * Line diff and three-way merge for docs (no dependencies).
 *
 * diffLines(a, b)  -> ops that turn a into b
 * merge3(base, mine, theirs) -> { text, conflicts }  (conflicts are marked like git does)
 */

export type DiffOp = { type: "same" | "add" | "del"; text: string; aLine?: number; bLine?: number };

function splitLines(text: string): string[] {
  if (!text) return [];
  const lines = text.split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  return lines;
}

/** Longest common subsequence diff on lines, with common prefix/suffix trimmed first. */
export function diffLines(a: string, b: string): DiffOp[] {
  const A = splitLines(a);
  const B = splitLines(b);
  let start = 0;
  while (start < A.length && start < B.length && A[start] === B[start]) start++;
  let endA = A.length;
  let endB = B.length;
  while (endA > start && endB > start && A[endA - 1] === B[endB - 1]) {
    endA--;
    endB--;
  }
  const ops: DiffOp[] = [];
  for (let i = 0; i < start; i++) ops.push({ type: "same", text: A[i], aLine: i + 1, bLine: i + 1 });

  const a2 = A.slice(start, endA);
  const b2 = B.slice(start, endB);
  const n = a2.length;
  const m = b2.length;
  if (n * m > 4_000_000) {
    // Too big for the table: show it as one replaced block.
    a2.forEach((t, i) => ops.push({ type: "del", text: t, aLine: start + i + 1 }));
    b2.forEach((t, j) => ops.push({ type: "add", text: t, bLine: start + j + 1 }));
  } else if (n || m) {
    const w = m + 1;
    const table = new Uint32Array((n + 1) * (m + 1));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        table[i * w + j] = a2[i] === b2[j] ? table[(i + 1) * w + j + 1] + 1 : Math.max(table[(i + 1) * w + j], table[i * w + j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && a2[i] === b2[j]) {
        ops.push({ type: "same", text: a2[i], aLine: start + i + 1, bLine: start + j + 1 });
        i++;
        j++;
      } else if (i < n && (j >= m || table[(i + 1) * w + j] >= table[i * w + j + 1])) {
        ops.push({ type: "del", text: a2[i], aLine: start + i + 1 });
        i++;
      } else {
        ops.push({ type: "add", text: b2[j], bLine: start + j + 1 });
        j++;
      }
    }
  }
  for (let k = 0; k < A.length - endA; k++) {
    ops.push({ type: "same", text: A[endA + k], aLine: endA + k + 1, bLine: endB + k + 1 });
  }
  return ops;
}

export function diffStats(ops: DiffOp[]): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const o of ops) {
    if (o.type === "add") added++;
    else if (o.type === "del") removed++;
  }
  return { added, removed };
}

type Hunk = { start: number; end: number; lines: string[] };

/** Changed regions of `other` relative to `base`: base[start, end) is replaced by `lines`. */
function hunks(base: string[], other: string[]): Hunk[] {
  const ops = diffLines(base.join("\n"), other.join("\n"));
  const out: Hunk[] = [];
  let pos = 0;
  let cur: Hunk | null = null;
  for (const op of ops) {
    if (op.type === "same") {
      if (cur) out.push(cur);
      cur = null;
      pos++;
    } else if (op.type === "del") {
      if (!cur) cur = { start: pos, end: pos, lines: [] };
      cur.end = pos + 1;
      pos++;
    } else {
      if (!cur) cur = { start: pos, end: pos, lines: [] };
      cur.lines.push(op.text);
    }
  }
  if (cur) out.push(cur);
  return out;
}

function applyHunks(base: string[], start: number, end: number, hs: Hunk[]): string[] {
  const out: string[] = [];
  let pos = start;
  for (const h of hs) {
    out.push(...base.slice(pos, h.start));
    out.push(...h.lines);
    pos = h.end;
  }
  out.push(...base.slice(pos, end));
  return out;
}

export type MergeResult = { text: string; conflicts: number };

export const CONFLICT_MINE = "<<<<<<< Your version";
export const CONFLICT_SPLIT = "=======";
export const CONFLICT_THEIRS = ">>>>>>> Saved version";

/** Three-way line merge. Changes on both sides of the same lines become conflict blocks. */
export function merge3(baseText: string, mineText: string, theirsText: string): MergeResult {
  const base = splitLines(baseText);
  const mine = splitLines(mineText);
  const theirs = splitLines(theirsText);
  const A = hunks(base, mine);
  const B = hunks(base, theirs);
  const out: string[] = [];
  let pos = 0;
  let ia = 0;
  let ib = 0;
  let conflicts = 0;
  const overlaps = (h: Hunk, s: number, e: number) => h.start <= e && h.end >= s;
  while (ia < A.length || ib < B.length) {
    const first = ib >= B.length || (ia < A.length && A[ia].start <= B[ib].start) ? A[ia] : B[ib];
    let start = first.start;
    let end = first.end;
    const ga: Hunk[] = [];
    const gb: Hunk[] = [];
    let grew = true;
    while (grew) {
      grew = false;
      while (ia < A.length && overlaps(A[ia], start, end)) {
        ga.push(A[ia]);
        start = Math.min(start, A[ia].start);
        end = Math.max(end, A[ia].end);
        ia++;
        grew = true;
      }
      while (ib < B.length && overlaps(B[ib], start, end)) {
        gb.push(B[ib]);
        start = Math.min(start, B[ib].start);
        end = Math.max(end, B[ib].end);
        ib++;
        grew = true;
      }
    }
    out.push(...base.slice(pos, start));
    const a = ga.length ? applyHunks(base, start, end, ga) : null;
    const b = gb.length ? applyHunks(base, start, end, gb) : null;
    if (a && b) {
      if (a.join("\n") === b.join("\n")) out.push(...a);
      else {
        conflicts++;
        out.push(CONFLICT_MINE, ...a, CONFLICT_SPLIT, ...b, CONFLICT_THEIRS);
      }
    } else out.push(...(a ?? b ?? []));
    pos = end;
  }
  out.push(...base.slice(pos));
  const text = out.join("\n");
  const endsWithNewline = mineText.endsWith("\n") || theirsText.endsWith("\n");
  return { text: text && endsWithNewline ? text + "\n" : text, conflicts };
}

export function hasConflictMarkers(text: string): boolean {
  return text.includes(CONFLICT_MINE) && text.includes(CONFLICT_THEIRS);
}
