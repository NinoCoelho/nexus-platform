// Montagem/leitura mínima do frontmatter de SKILL.md (formulário ⇄ texto cru).
// Só os campos que o formulário edita são estruturados; qualquer outra chave
// do frontmatter é preservada literalmente em `extra`.

import type { KeyReq } from "./api";

export type SkillForm = {
  name: string;
  description: string;
  tags: string[];
  keys: KeyReq[];
  extra: string;
  body: string;
};

export const NAME_RE = /^[a-z][a-z0-9-]{0,63}$/;

export function slugify(s: string): string {
  const slug = s
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .replace(/^[^a-z]+/, "")
    .slice(0, 48)
    .replace(/-+$/, "");
  return slug;
}

const q = (s: string) => JSON.stringify(s);

export function composeSkill(f: SkillForm): string {
  const lines = ["---", `name: ${f.name.trim()}`, `description: ${q(f.description.trim())}`];
  if (f.tags.length) lines.push(`tags: [${f.tags.map(q).join(", ")}]`);
  if (f.keys.length) {
    lines.push("requires_keys:");
    for (const k of f.keys) {
      lines.push(`  - name: ${k.name}`);
      if (k.help) lines.push(`    help: ${q(k.help)}`);
      if (k.url) lines.push(`    url: ${q(k.url)}`);
    }
  }
  if (f.extra.trim()) lines.push(f.extra.trimEnd());
  lines.push("---", "", f.body.replace(/^\n+/, "").trimEnd(), "");
  return lines.join("\n");
}

function scalar(v: string): string {
  const t = v.trim();
  if (t.startsWith('"')) {
    try { return JSON.parse(t) as string; } catch { /* cai no strip */ }
  }
  if ((t.startsWith("'") && t.endsWith("'") && t.length > 1)) return t.slice(1, -1).replace(/''/g, "'");
  return t.replace(/^"|"$/g, "");
}

function flowList(v: string): string[] {
  const inner = v.trim().replace(/^\[/, "").replace(/\]$/, "");
  return inner.split(",").map(scalar).filter(Boolean);
}

/** null quando o frontmatter não cabe no formulário (use o modo cru). */
export function parseSkill(raw: string): SkillForm | null {
  const m = raw.replace(/\r\n/g, "\n").match(/^---\n([\s\S]*?)\n---\n?([\s\S]*)$/);
  if (!m) return null;
  // blocos de topo: uma chave + suas linhas indentadas / itens "- ".
  const blocks: { key: string; lines: string[] }[] = [];
  for (const line of m[1].split("\n")) {
    const top = line.match(/^([A-Za-z_][\w-]*):(.*)$/);
    if (top) blocks.push({ key: top[1], lines: [line] });
    else if (blocks.length) blocks[blocks.length - 1].lines.push(line);
  }
  const form: SkillForm = { name: "", description: "", tags: [], keys: [], extra: "", body: m[2].replace(/^\n+/, "") };
  const extra: string[] = [];
  for (const b of blocks) {
    const first = b.lines[0].slice(b.key.length + 1).trim();
    const rest = b.lines.slice(1).filter((l) => l.trim());
    if (b.key === "name" && first && !rest.length && !/^[|>]/.test(first)) form.name = scalar(first);
    else if (b.key === "description" && first && !rest.length && !/^[|>]/.test(first)) form.description = scalar(first);
    else if (b.key === "tags" && first.startsWith("[") && !rest.length) form.tags = flowList(first);
    else if (b.key === "tags" && !first && rest.every((l) => /^\s*-\s+\S/.test(l)))
      form.tags = rest.map((l) => scalar(l.replace(/^\s*-\s+/, "")));
    else if (b.key === "requires_keys" && first.startsWith("[") && !rest.length)
      form.keys = flowList(first).map((name) => ({ name }));
    else if (b.key === "requires_keys" && !first) {
      const keys: KeyReq[] = [];
      for (const l of rest) {
        const item = l.match(/^\s*-\s+(.*)$/);
        if (item) {
          const kv = item[1].match(/^(name|help|url):\s*(.*)$/);
          keys.push(kv ? ({ name: "", [kv[1]]: scalar(kv[2]) } as KeyReq) : { name: scalar(item[1]) });
          continue;
        }
        const kv = l.trim().match(/^(name|help|url):\s*(.*)$/);
        if (!kv || !keys.length) return null;
        (keys[keys.length - 1] as Record<string, string>)[kv[1]] = scalar(kv[2]);
      }
      if (keys.some((k) => !k.name)) return null;
      form.keys = keys;
    } else extra.push(...b.lines);
  }
  if (!form.name || !form.description) return null;
  form.extra = extra.join("\n");
  return form;
}

export const SCAFFOLD_BODY = `# {{titulo}}

## Quando usar

Descreva em que situações o agente deve recorrer a esta skill.

## Passos

1. Primeiro passo.
2. Segundo passo.

## Observações

Cuidados, limites e exemplos.
`;

export function scaffoldFromAsk(ask: string): SkillForm {
  const name = slugify(ask.split(/\s+/).slice(0, 5).join(" ")) || "nova-skill";
  const title = ask.trim().replace(/\s+/g, " ").slice(0, 80);
  return {
    name,
    description: title ? `Use quando o usuário pedir: ${title}` : "",
    tags: [],
    keys: [],
    extra: "",
    body: SCAFFOLD_BODY.replace("{{titulo}}", title || name),
  };
}
