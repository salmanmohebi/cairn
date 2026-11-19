#!/usr/bin/env node
/**
 * Design-system grep (PLAN B2, docs/DESIGN.md). Fails (exit 1) when web/src has:
 *   - a font size below 12 px written as an arbitrary value (text-[10px], text-[11px], text-[9.5px], …)
 *   - a raw Tailwind palette color that must be a token (amber-, sky-, pink-, emerald-) outside index.css
 *
 *   node web/scripts/check-design.mjs [src-dir]
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const src = resolve(process.argv[2] ?? join(import.meta.dirname, "..", "src"));
const SMALL_TEXT = /\btext-\[(\d+(?:\.\d+)?)px\]/g;
const RAW_COLOR = /(?<![\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|from|to|via|fill|stroke|outline|shadow|decoration|accent|divide|placeholder|caret)-(?:amber|sky|pink|emerald)-\d{2,3}\b/g;

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* walk(p);
    else if (/\.(tsx?|css)$/.test(name)) yield p;
  }
}

const problems = [];
for (const file of walk(src)) {
  const rel = relative(src, file);
  const lines = readFileSync(file, "utf8").split("\n");
  lines.forEach((line, i) => {
    for (const m of line.matchAll(SMALL_TEXT)) {
      if (Number(m[1]) < 12) problems.push(`${rel}:${i + 1}: ${m[0]} is below 12 px; use text-meta`);
    }
    if (rel !== "index.css") {
      for (const m of line.matchAll(RAW_COLOR)) problems.push(`${rel}:${i + 1}: ${m[0]} is a raw palette color; use a token from index.css`);
    }
  });
}
if (problems.length) {
  console.log(problems.join("\n"));
  console.log(`check-design: ${problems.length} problem(s). See docs/DESIGN.md.`);
  process.exit(1);
}
console.log("check-design: ok");
