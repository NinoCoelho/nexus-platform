// Confere os dicionários: mesmos namespaces e chaves nos 3 idiomas, mesmos
// placeholders {x}, nada vazio, pares de plural completos. Falha o build.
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
const seen = new Map(); // chave → namespace (chave única no projeto)
for (const ns of [...namespaces].sort()) {
  for (const l of LANGS) if (!dicts[l].has(ns)) bad(`namespace "${ns}" não existe em ${l}`);
  const base = dicts.pt.get(ns);
  if (!base) continue;
  for (const [key, val] of Object.entries(base)) {
    if (seen.has(key) && seen.get(key) !== ns) bad(`chave "${key}" repetida em "${ns}" e "${seen.get(key)}"`);
    seen.set(key, ns);
    for (const l of LANGS) {
      const d = dicts[l].get(ns);
      if (!d) continue;
      if (!(key in d)) { bad(`${l}/${ns}: falta a chave "${key}"`); continue; }
      const v = d[key];
      const items = Array.isArray(v) ? v : [v];
      if (!items.length || items.some((s) => typeof s !== "string" || !s.trim())) bad(`${l}/${ns}: "${key}" vazio ou inválido`);
      if (Array.isArray(val) !== Array.isArray(v)) bad(`${l}/${ns}: "${key}" é ${Array.isArray(v) ? "lista" : "texto"} mas em pt é ${Array.isArray(val) ? "lista" : "texto"}`);
      if (placeholders(v) !== placeholders(val)) bad(`${l}/${ns}: "${key}" tem placeholders diferentes de pt ({${placeholders(v)}} × {${placeholders(val)}})`);
    }
  }
  for (const l of LANGS) {
    const d = dicts[l].get(ns) ?? {};
    for (const key of Object.keys(d)) if (!(key in base)) bad(`${l}/${ns}: "${key}" não existe em pt (fonte)`);
    for (const key of Object.keys(d)) {
      const m = key.match(/^(.*)_(zero|one|two|few|many)$/);
      if (m && !(`${m[1]}_other` in d)) bad(`${l}/${ns}: "${key}" sem "${m[1]}_other"`);
    }
  }
}

if (problems.length) {
  console.error(`i18n: ${problems.length} problema(s)\n - ` + problems.join("\n - "));
  process.exit(1);
}
const total = [...seen.keys()].length;
console.log(`i18n ok: ${namespaces.size} namespaces, ${total} chaves × ${LANGS.length} idiomas`);
