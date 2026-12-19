// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Checks the dictionaries: same namespaces and keys in the 3 languages, same
// {x} placeholders, nothing empty, complete plural pairs. Fails the build.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = new URL("../src/i18n/", import.meta.url).pathname;
const LANGS = ["pt", "en", "es"];
const problems = [];
const bad = (m) => problems.push(m);

const load = (lang) => {
  const out = new Map();
  for (const f of readdirSync(join(ROOT, lang)).filter((n) => n.endsWith(".json")).sort()) {
    out.set(f.replace(/\.json$/, ""), JSON.parse(readFileSync(join(ROOT, lang, f), "utf8")));
  }
  return out;
};
const dicts = Object.fromEntries(LANGS.map((l) => [l, load(l)]));
const placeholders = (v) => {
  const s = new Set();
  for (const item of Array.isArray(v) ? v : [v]) for (const m of String(item).matchAll(/\{(\w+)\}/g)) s.add(m[1]);
  return [...s].sort().join(",");
};

const namespaces = new Set(LANGS.flatMap((l) => [...dicts[l].keys()]));
const seen = new Map(); // key → namespace (key unique across the project)
for (const ns of [...namespaces].sort()) {
  for (const l of LANGS) if (!dicts[l].has(ns)) bad(`namespace "${ns}" does not exist in ${l}`);
  const base = dicts.pt.get(ns);
  if (!base) continue;
  for (const [key, val] of Object.entries(base)) {
    if (seen.has(key) && seen.get(key) !== ns) bad(`key "${key}" repeated in "${ns}" and "${seen.get(key)}"`);
    seen.set(key, ns);
    for (const l of LANGS) {
      const d = dicts[l].get(ns);
      if (!d) continue;
      if (!(key in d)) { bad(`${l}/${ns}: falta a key "${key}"`); continue; }
      const v = d[key];
      const items = Array.isArray(v) ? v : [v];
      if (!items.length || items.some((s) => typeof s !== "string" || !s.trim())) bad(`${l}/${ns}: "${key}" empty or invalid`);
      if (Array.isArray(val) !== Array.isArray(v)) bad(`${l}/${ns}: "${key}" is ${Array.isArray(v) ? "a list" : "text"} but in pt it is ${Array.isArray(val) ? "a list" : "text"}`);
      if (placeholders(v) !== placeholders(val)) bad(`${l}/${ns}: "${key}" has placeholders different from pt ({${placeholders(v)}} × {${placeholders(val)}})`);
    }
  }
  for (const l of LANGS) {
    const d = dicts[l].get(ns) ?? {};
    for (const key of Object.keys(d)) if (!(key in base)) bad(`${l}/${ns}: "${key}" does not exist in pt (source)`);
    for (const key of Object.keys(d)) {
      const m = key.match(/^(.*)_(zero|one|two|few|many)$/);
      if (m && !(`${m[1]}_other` in d)) bad(`${l}/${ns}: "${key}" missing "${m[1]}_other"`);
    }
  }
}

if (problems.length) {
  console.error(`i18n: ${problems.length} problema(s)\n - ` + problems.join("\n - "));
  process.exit(1);
}
const total = [...seen.keys()].length;
console.log(`i18n ok: ${namespaces.size} namespaces, ${total} keys × ${LANGS.length} languages`);
