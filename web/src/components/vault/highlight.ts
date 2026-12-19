// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Realce de sintaxe mínimo (sem dependência): comentários, strings, números e
 * palavras-chave. Devolve segmentos { text, cls } para renderizar como spans. */
export type Seg = { text: string; cls?: "c" | "s" | "n" | "k" };

const KW = new Set((
  "abstract as async await break case catch class const continue def default defer del do elif else enum except " +
  "export extends false finally fn for from func function go if impl import in interface is lambda let loop match " +
  "mod mut new nil none null package pass priv private pub public raise return self static struct super switch " +
  "this throw true try type typeof use var void while with yield select insert update delete create table where " +
  "join group order by limit"
).split(" "));

const CODE_EXT = new Set([
  "js", "jsx", "ts", "tsx", "mjs", "cjs", "py", "rb", "go", "rs", "java", "kt", "c", "h", "cpp", "hpp", "cs",
  "php", "sh", "bash", "zsh", "sql", "yml", "yaml", "toml", "ini", "css", "scss", "html", "xml", "swift", "lua",
]);
const TEXT_EXT = new Set(["txt", "log", "env", "conf", "cfg", "gitignore", "rst"]);

export type PreviewKind = "markdown" | "csv" | "image" | "pdf" | "audio" | "video" | "json" | "code" | "text" | "binary";

export function previewKind(path: string): PreviewKind {
  const ext = (path.split(".").pop() ?? "").toLowerCase();
  if (ext === "md" || ext === "mdx" || ext === "markdown") return "markdown";
  if (ext === "csv" || ext === "tsv") return "csv";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "avif", "ico"].includes(ext)) return "image";
  if (ext === "pdf") return "pdf";
  if (["mp3", "wav", "ogg", "m4a", "flac", "opus", "aac"].includes(ext)) return "audio";
  if (["mp4", "webm", "mov", "m4v", "ogv"].includes(ext)) return "video";
  if (ext === "json" || ext === "jsonl") return "json";
  if (CODE_EXT.has(ext)) return "code";
  if (TEXT_EXT.has(ext)) return "text";
  return "binary";
}

const TOKEN = /(\/\/[^\n]*|#[^\n]*|--[^\n]*|\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|(\b\d+(?:\.\d+)?\b)|(\b[A-Za-z_]\w*\b)/g;

export function highlight(code: string): Seg[] {
  const out: Seg[] = [];
  let last = 0;
  for (const m of code.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    const kw = m[4] && KW.has(m[4].toLowerCase()) ? m[4] : null;
    if (m[4] && !kw) continue;
    if (i > last) out.push({ text: code.slice(last, i) });
    out.push({ text: m[0], cls: m[1] ? "c" : m[2] ? "s" : m[3] ? "n" : "k" });
    last = i + m[0].length;
  }
  if (last < code.length) out.push({ text: code.slice(last) });
  return out;
}
