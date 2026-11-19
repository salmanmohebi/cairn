#!/usr/bin/env node
/**
 * JS budget per route (PLAN A14, SPEC-V2 quality bar). Run after `vite build`:
 *
 *   node web/scripts/check-bundle.mjs [dist-dir]
 *
 * For each route below it adds up the raw size of the JavaScript a browser must load before the
 * route can show: the entry chunk from index.html, the route chunk, and every chunk they import
 * statically (dynamic `import()` is not counted: that code loads only when it is used).
 *   - "route" = what the route adds on top of the app shell (entry + its static imports: React,
 *     router, layout). This is the number the budget is about (PLAN A14: doc read view < 450 KB).
 *   - "total" = shell + route, with a looser guard so the shell does not grow without notice.
 * It fails (exit 1) when a route is over a budget, or when its static closure contains a heavy
 * library that must stay lazy (CodeMirror, KaTeX, Mermaid).
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

const KB = 1024;
/** route chunk name (file name before the hash) -> budgets in KB of raw JS */
const BUDGETS = {
  DocPage: { route: 450, total: 1100 },
};
/** markers of libraries that must never be in the static closure of a read view */
const FORBIDDEN = [
  { name: "CodeMirror", pattern: /Unrecognized extension value in extension set/ },
  { name: "KaTeX", pattern: /KaTeX parse error|katex-display|\\\\displaystyle/ },
  { name: "Mermaid", pattern: /flowchart-v2/ },
];

const dist = resolve(process.argv[2] ?? join(import.meta.dirname, "..", "dist"));
const assets = join(dist, "assets");
if (!existsSync(join(dist, "index.html")) || !existsSync(assets)) {
  console.error(`check-bundle: no build in ${dist}. Run "npm --prefix web run build" first.`);
  process.exit(2);
}

const files = readdirSync(assets).filter((f) => f.endsWith(".js"));
const cache = new Map();
const read = (f) => {
  if (!cache.has(f)) cache.set(f, readFileSync(join(assets, f), "utf8"));
  return cache.get(f);
};
/** static imports of a chunk: `import … from "./x.js"`, `import "./x.js"`, `export … from "./x.js"` */
const staticImports = (f) => {
  const src = read(f);
  const out = new Set();
  for (const m of src.matchAll(/(?:\bfrom|\bimport)\s*["']\.\/([^"']+\.js)["']/g)) out.add(m[1]);
  return [...out].filter((x) => files.includes(x));
};
const closure = (roots) => {
  const seen = new Set();
  const stack = [...roots];
  while (stack.length) {
    const f = stack.pop();
    if (seen.has(f)) continue;
    seen.add(f);
    stack.push(...staticImports(f));
  }
  return seen;
};

const html = readFileSync(join(dist, "index.html"), "utf8");
const entry = /<script[^>]+type="module"[^>]+src="\/assets\/([^"]+\.js)"/.exec(html)?.[1];
if (!entry) {
  console.error("check-bundle: no module entry script in index.html");
  process.exit(2);
}

let failed = false;
for (const [route, budget] of Object.entries(BUDGETS)) {
  const chunk = files.find((f) => f.startsWith(`${route}-`));
  if (!chunk) {
    console.error(`check-bundle: no chunk for route ${route} (is the page lazy-loaded in routes.tsx?)`);
    failed = true;
    continue;
  }
  const shell = closure([entry]);
  const all = closure([entry, chunk]);
  const size = (set) => [...set].reduce((n, f) => n + statSync(join(assets, f)).size, 0) / KB;
  const totalKb = size(all);
  const routeOnly = new Set([...all].filter((f) => !shell.has(f)));
  const routeKb = size(routeOnly);
  const ok = routeKb <= budget.route && totalKb <= budget.total;
  console.log(
    `${ok ? "ok  " : "FAIL"} ${route}: route ${routeKb.toFixed(0)} KB (budget ${budget.route}), total with shell ${totalKb.toFixed(0)} KB (budget ${budget.total}), ${all.size} chunks`,
  );
  if (!ok) {
    failed = true;
    const top = [...all].map((f) => [f, statSync(join(assets, f)).size]).sort((a, b) => b[1] - a[1]).slice(0, 8);
    for (const [f, n] of top) console.log(`       ${(n / KB).toFixed(0).padStart(5)} KB  ${f}${shell.has(f) ? "  (shell)" : ""}`);
  }
  // heavy libraries must not be in the route's own static closure (the entry may not have them either)
  for (const lib of FORBIDDEN) {
    const hit = [...all].find((f) => lib.pattern.test(read(f)));
    if (hit) {
      console.log(`FAIL ${route}: ${lib.name} is loaded statically (in ${hit}); load it with import() only when it is used`);
      failed = true;
    }
  }
}
process.exit(failed ? 1 : 0);
