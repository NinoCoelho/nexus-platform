// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Tipo de renderização de um arquivo do vault, decidido por extensão + frontmatter. */
export type VaultKind = "kanban" | "datatable" | "calendar" | "dashboard" | "csv" | "markdown" | "text" | "image" | "pdf" | "other";

const FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/;

/** Separa o bloco `---…---` do início do texto (frontmatter vazio se não houver). */
export function splitFrontmatter(text: string): { frontmatter: string; body: string } {
  const m = FRONTMATTER.exec(text);
  if (!m) return { frontmatter: "", body: text };
  return { frontmatter: m[0], body: text.slice(m[0].length) };
}

export function kindByExtension(path: string): VaultKind {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  if (["md", "mdx", "markdown"].includes(ext)) return "markdown";
  if (["csv", "tsv"].includes(ext)) return "csv";
  if (["txt", "json", "log", "yaml", "yml", "toml"].includes(ext)) return "text";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
  if (ext === "pdf") return "pdf";
  return "other";
}

/** Refina "markdown" para kanban/datatable quando o frontmatter traz o plugin. */
export function detectVaultKind(path: string, text?: string | null): VaultKind {
  const base = kindByExtension(path);
  if (base !== "markdown" || !text) return base;
  const { frontmatter } = splitFrontmatter(text);
  if (/^kanban-plugin:/m.test(frontmatter)) return "kanban";
  if (/^data-table-plugin:/m.test(frontmatter)) return "datatable";
  if (/^calendar-plugin:/m.test(frontmatter)) return "calendar";
  if (/^data-dashboard:/m.test(frontmatter)) return "dashboard";
  return base;
}

/** Tipos que têm visualização própria no lugar do markdown. */
export const APP_KINDS: readonly VaultKind[] = ["kanban", "datatable", "calendar", "dashboard", "csv"];
