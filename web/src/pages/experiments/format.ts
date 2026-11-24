/** Small text helpers for runs: numbers, deltas, seeds, "running for 12 min". */
import type { ComparePro, MetricDelta, MetricStat, ProRun } from "@/api/runs";

/** 0.21234 -> "0.212" (3 significant digits, the same in every cell of a table); big or tiny
 * values in short exponent form. */
export function fmtNum(v: number | null | undefined, digits = 3): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  if (v === 0) return "0";
  const a = Math.abs(v);
  if (a >= 1000 || a < 0.001) return v.toPrecision(3).replace(/\.?0+e/, "e");
  return String(Number(v.toPrecision(digits)));
}

/** "−0.04" / "+0.04" (with a real minus sign). */
export function fmtDelta(d: number): string {
  const s = fmtNum(Math.abs(d), 2);
  return `${d > 0 ? "+" : d < 0 ? "−" : "±"}${s}`;
}

/** "0.78 ± 0.02 (3 seeds)". */
export function meanPm(s: MetricStat, withCount = true): string {
  if (s.std === null) return fmtNum(s.mean);
  return `${fmtNum(s.mean)} ± ${fmtNum(s.std, 2)}${withCount ? ` (${s.n} seeds)` : ""}`;
}

/** Text color of a delta: better is ok, worse is danger, no change is muted. */
export function deltaTone(d: MetricDelta | { better: boolean | null }): string {
  return d.better === true ? "text-ok" : d.better === false ? "text-danger" : "text-muted";
}

/** "12 min", "3 h 5 min", "2 days". */
export function fmtFor(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "";
  const m = Math.max(0, Math.floor(seconds / 60));
  if (m < 1) return "less than a minute";
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60} min`;
  return `${Math.floor(h / 24)} days`;
}

/** The name the runs of a seed group share: "unet-mask-s1", "unet-mask-s2" -> "unet-mask". */
export function seedLabel(names: string[]): string {
  if (names.length === 0) return "";
  let prefix = names[0];
  for (const n of names.slice(1)) while (prefix && !n.startsWith(prefix)) prefix = prefix.slice(0, -1);
  return prefix.replace(/[-_ .]*(seed|s)?[-_ .]*$/i, "") || names[0];
}

/** One list row: a run, or the runs of one seed group folded into one. */
export type RunRowItem = {
  key: string;
  /** the runs of this row on the page */
  runs: ProRun[];
  head: ProRun;
  /** all runs of the seed group (also the ones not on this page) */
  ids: string[];
  seeds: number;
};

/** Fold runs that differ only by seed (same `seed_group`) into one row, in list order. */
export function foldSeeds(runs: ProRun[]): RunRowItem[] {
  const out: RunRowItem[] = [];
  const at = new Map<string, number>();
  for (const r of runs) {
    const g = r.seed_group;
    if (g && at.has(g)) {
      const item = out[at.get(g)!];
      item.runs.push(r);
      continue;
    }
    if (g) at.set(g, out.length);
    const ids = g && r.seeds ? r.seeds.run_ids : [r.id];
    out.push({ key: g ? `seeds:${g}` : r.id, runs: [r], head: r, ids, seeds: ids.length });
  }
  return out;
}

// ---------------------------------------------------------------- copy as a table

function cell(v: unknown): string {
  if (v === null || v === undefined) return "-";
  if (typeof v === "number") return fmtNum(v);
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

type Row = { key: string; cells: string[]; best: number | null };

function rowsOf(c: ComparePro, onlyDiff: boolean, withDelta: boolean): Row[] {
  const rows: Row[] = c.metrics.map((r) => ({
    key: r.key,
    best: r.best,
    cells: r.values.map((v, i) => {
      let s = cell(v);
      const sp = r.spread?.[i];
      if (sp !== null && sp !== undefined) s += ` ± ${fmtNum(sp, 2)}`;
      const d = r.deltas?.[i];
      if (withDelta && d !== null && d !== undefined) s += ` (${d > 0 ? "+" : ""}${fmtNum(d, 2)})`;
      return s;
    }),
  }));
  for (const r of [...c.config, ...c.details]) if (!onlyDiff || r.differs) rows.push({ key: r.key, best: null, cells: r.values.map(cell) });
  return rows;
}

/** The comparison as Markdown, LaTeX (booktabs, best in bold) or CSV. */
export function compareText(c: ComparePro, format: "markdown" | "latex" | "csv", onlyDiff = true): string {
  const cols = c.columns.map((x) => x.label);
  const rows = rowsOf(c, onlyDiff, format !== "csv");
  if (format === "csv") {
    const q = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
    return [["", ...cols], ...rows.map((r) => [r.key, ...r.cells])].map((line) => line.map(q).join(",")).join("\n") + "\n";
  }
  if (format === "latex") {
    const esc = (s: string) => s.replace(/([&%$#_{}])/g, "\\$1").replace(/±/g, "$\\pm$");
    const lines = [`\\begin{tabular}{l${"r".repeat(cols.length)}}`, "\\toprule", ["", ...cols.map(esc)].join(" & ") + " \\\\", "\\midrule"];
    for (const r of rows) lines.push([esc(r.key), ...r.cells.map((s, i) => (r.best === i ? `\\textbf{${esc(s)}}` : esc(s)))].join(" & ") + " \\\\");
    lines.push("\\bottomrule", "\\end{tabular}");
    return lines.join("\n") + "\n";
  }
  const md = (s: string) => s.replace(/\|/g, "\\|");
  const lines = [`| ${["", ...cols.map(md)].join(" | ")} |`, `|${"---|".repeat(cols.length + 1)}`];
  for (const r of rows) lines.push(`| ${[md(r.key), ...r.cells.map((s, i) => (r.best === i ? `**${md(s)}**` : md(s)))].join(" | ")} |`);
  return lines.join("\n") + "\n";
}
