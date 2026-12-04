#!/usr/bin/env node
// Fails if a production build (.next) contains the dev mock layer. Run after `npm run build`.
// Every file in frontend/mocks carries no special marker, so we look for strings only the mock layer has.
import { readdirSync, readFileSync, statSync, existsSync } from "node:fs";
import { join } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const OUT = join(ROOT, ".next");
const MARKERS = ["STEPWISE_MOCK_LAYER", "openapi-msw", "mockServiceWorker"];

if (!existsSync(join(OUT, "BUILD_ID"))) {
  console.error("check:no-mocks: no production build in .next; run `npm run build` first");
  process.exit(1);
}
const walk = (d) => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n)) : [join(d, n)]));
const hits = [];
for (const dir of ["static", "server"].map((d) => join(OUT, d)).filter(existsSync)) {
  for (const f of walk(dir).filter((f) => /\.(js|mjs|cjs|html|json|map)$/.test(f) && !f.endsWith(".map"))) {
    const text = readFileSync(f, "utf8");
    for (const m of MARKERS) if (text.includes(m)) hits.push(`${f.slice(ROOT.length)}: ${m}`);
  }
}
if (hits.length) {
  console.error(`check:no-mocks: the production build contains mock code:\n  ${hits.join("\n  ")}`);
  process.exit(1);
}
console.log("check:no-mocks: production build has no mock layer");
