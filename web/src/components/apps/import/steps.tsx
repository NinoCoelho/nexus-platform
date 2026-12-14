import { useCallback, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, File, FileSpreadsheet, FileText, Folder, Package, TriangleAlert } from "lucide-react";
import type { ImportCsvInfo, ImportTreeNode } from "../api/vault";

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const SOURCE_LABELS: Record<string, string> = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini" };

function collectPaths(node: ImportTreeNode): string[] {
  const paths = [node.path];
  for (const c of node.children ?? []) paths.push(...collectPaths(c));
  return paths;
}

function FileIcon({ node }: { node: ImportTreeNode }) {
  if (node.type === "dir") return <Folder size={14} />;
  const ext = node.name.split(".").pop()?.toLowerCase() ?? "";
  if (["md", "mdx", "markdown", "txt"].includes(ext)) return <FileText size={14} />;
  if (["csv", "tsv"].includes(ext)) return <FileSpreadsheet size={14} />;
  if (["zip", "tar", "gz"].includes(ext)) return <Package size={14} />;
  return <File size={14} />;
}

// ── 1. Seleção de arquivos ───────────────────────────────────────────────────

export function FileSelectStep({ tree, checkedPaths, onCheck, fileCount, totalSize }: {
  tree: ImportTreeNode[];
  checkedPaths: Set<string>;
  onCheck: (paths: Set<string>) => void;
  fileCount: number;
  totalSize: number;
}) {
  const allPaths = useMemo(() => tree.flatMap(collectPaths), [tree]);
  const allChecked = allPaths.every((p) => checkedPaths.has(p));

  const toggle = useCallback((node: ImportTreeNode) => {
    const next = new Set(checkedPaths);
    if (node.type === "dir" && node.children) {
      const all = collectPaths(node);
      const allIn = all.every((p) => next.has(p));
      for (const p of all) { if (allIn) next.delete(p); else next.add(p); }
    } else if (next.has(node.path)) next.delete(node.path);
    else next.add(node.path);
    onCheck(next);
  }, [checkedPaths, onCheck]);

  return (
    <div className="ax-imp-select">
      <div className="ax-imp-select-head">
        <button className="link" onClick={() => onCheck(allChecked ? new Set() : new Set(allPaths))}>
          {allChecked ? "Desselecionar tudo" : "Selecionar tudo"}
        </button>
        <span className="ax-imp-muted">{fileCount} arquivos · {formatSize(totalSize)}</span>
      </div>
      <div className="ax-imp-tree" role="tree">
        {tree.map((n) => (
          <TreeNode key={n.path} node={n} depth={0} checked={checkedPaths} onToggle={toggle} />
        ))}
      </div>
    </div>
  );
}

function TreeNode({ node, depth, checked, onToggle }: {
  node: ImportTreeNode;
  depth: number;
  checked: Set<string>;
  onToggle: (node: ImportTreeNode) => void;
}) {
  const [open, setOpen] = useState(depth < 1);
  const childPaths = node.children ? collectPaths(node) : [];
  const n = childPaths.filter((p) => checked.has(p)).length;
  const indeterminate = childPaths.length > 0 && n > 0 && n < childPaths.length;
  return (
    <div>
      <div className="ax-imp-row" style={{ paddingLeft: depth * 20 + 8 }} onClick={() => onToggle(node)}>
        {node.type === "dir" ? (
          <button
            className="ax-imp-caret"
            aria-label={open ? "Recolher" : "Expandir"}
            onClick={(e) => { e.stopPropagation(); setOpen(!open); }}
          >
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          </button>
        ) : <span className="ax-imp-caret" />}
        <input
          type="checkbox"
          aria-label={node.name}
          checked={checked.has(node.path) || indeterminate}
          ref={(el) => { if (el) el.indeterminate = indeterminate; }}
          onChange={() => onToggle(node)}
          onClick={(e) => e.stopPropagation()}
        />
        <span className="ax-imp-icon"><FileIcon node={node} /></span>
        <span className="ax-imp-name">{node.name}</span>
        {node.type === "file" && node.size != null && <span className="ax-imp-size">{formatSize(node.size)}</span>}
      </div>
      {open && node.children?.map((c) => (
        <TreeNode key={c.path} node={c} depth={depth + 1} checked={checked} onToggle={onToggle} />
      ))}
    </div>
  );
}

// ── 2. Formato de exportação ─────────────────────────────────────────────────

export function ExportFormatStep({ format, count, mode, onChange }: {
  format: string;
  count: number;
  mode: "conversations" | "raw";
  onChange: (m: "conversations" | "raw") => void;
}) {
  const label = SOURCE_LABELS[format] || format;
  const opts: { id: "conversations" | "raw"; title: string; desc: string }[] = [
    { id: "conversations", title: "Importar como conversas", desc: "Cada conversa se torna um arquivo markdown legível com mensagens formatadas." },
    { id: "raw", title: "Importar arquivos brutos", desc: "Armazena os arquivos JSON como estão no vault sem conversão." },
  ];
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-banner">
        <Package size={20} />
        <div>
          <div className="ax-imp-strong">Exportação do {label} detectada — {count} conversas</div>
          <div className="ax-imp-muted">Este arquivo contém conversas exportadas do {label}.</div>
        </div>
      </div>
      {opts.map((o) => (
        <label key={o.id} className={`ax-imp-option${mode === o.id ? " on" : ""}`}>
          <input type="radio" name="ax-export-mode" checked={mode === o.id} onChange={() => onChange(o.id)} />
          <div>
            <div className="ax-imp-strong">{o.title}</div>
            <div className="ax-imp-muted">{o.desc}</div>
          </div>
        </label>
      ))}
    </div>
  );
}

// ── 3. Opções de CSV ─────────────────────────────────────────────────────────

export function CsvOptionsStep({ csvs, modes, onChange }: {
  csvs: ImportCsvInfo[];
  modes: Record<string, "as_is" | "app">;
  onChange: (m: Record<string, "as_is" | "app">) => void;
}) {
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">Arquivos CSV detectados</div>
      <div className="ax-imp-muted">Escolha como lidar com os arquivos CSV desta importação.</div>
      <table className="ax-imp-table">
        <thead>
          <tr><th>Arquivo</th><th>Colunas</th><th>Linhas</th><th>Tamanho</th><th>Ação</th></tr>
        </thead>
        <tbody>
          {csvs.map((c) => (
            <tr key={c.path}>
              <td title={c.path}>{c.name}</td>
              <td>{c.column_count}</td>
              <td>~{c.estimated_rows}</td>
              <td>{formatSize(c.size)}</td>
              <td>
                <select
                  className="ax-imp-select-ctl"
                  aria-label={`Ação para ${c.name}`}
                  value={modes[c.path] || "as_is"}
                  onChange={(e) => onChange({ ...modes, [c.path]: e.target.value as "as_is" | "app" })}
                >
                  <option value="as_is">Importar como está</option>
                  <option value="app">Processar como app</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {csvs.some((c) => modes[c.path] === "app") && (
        <div className="ax-imp-note">
          O agente analisará a estrutura dos dados, identificará entidades e relacionamentos, e criará tabelas de dados relacionadas no seu vault.
        </div>
      )}
    </div>
  );
}

// ── 4. Processamento + destino ───────────────────────────────────────────────

export function ProcessStep(p: {
  prompt: string;
  onPromptChange: (v: string) => void;
  keepOriginals: boolean;
  onKeepOriginalsChange: (v: boolean) => void;
  destDir: string;
  onDestDirChange: (v: string) => void;
  fileCount: number;
}) {
  return (
    <div className="ax-imp-stack">
      <label className="ax-imp-strong" htmlFor="ax-imp-prompt">Prompt de processamento (opcional)</label>
      <textarea
        id="ax-imp-prompt"
        className="ax-imp-textarea"
        value={p.prompt}
        onChange={(e) => p.onPromptChange(e.target.value)}
        placeholder="ex: Traduzir para inglês, Resumir cada arquivo, Extrair pontos-chave…"
        rows={3}
      />
      <div className="ax-imp-muted">Deixe vazio para pular o processamento de arquivos.</div>
      {p.prompt.trim() && (
        <>
          <div className="ax-imp-banner ax-imp-warn">
            <TriangleAlert size={18} />
            <div>
              <div>Cada um dos {p.fileCount} arquivos selecionados será processado individualmente pelo modelo configurado.</div>
              <div className="ax-imp-muted">Se estiver usando um modelo em nuvem, todo o conteúdo dos arquivos será enviado ao provedor da API.</div>
              <div className="ax-imp-muted">O raciocínio está desativado — apenas conclusão simples de prompt é usada.</div>
            </div>
          </div>
          <label className="ax-imp-check">
            <input type="checkbox" checked={p.keepOriginals} onChange={(e) => p.onKeepOriginalsChange(e.target.checked)} />
            Manter arquivos originais junto com as versões processadas
          </label>
        </>
      )}
      <label className="ax-imp-strong" htmlFor="ax-imp-dest">Pasta de destino</label>
      <input
        id="ax-imp-dest"
        className="ax-imp-input"
        value={p.destDir}
        onChange={(e) => p.onDestDirChange(e.target.value)}
        placeholder="ex: minha-importacao"
      />
    </div>
  );
}

// ── 5. Confirmação ───────────────────────────────────────────────────────────

export function ConfirmStep(p: {
  fileCount: number;
  totalSize: number;
  processPrompt: string;
  csvApps: string[];
  exportFormat?: { format: string; conversation_count: number } | null;
  exportMode: "conversations" | "raw";
  destDir: string;
  keepOriginals: boolean;
}) {
  const items: { label: string; value: string }[] = [
    { label: "Arquivos para importar", value: `${p.fileCount} arquivos (${formatSize(p.totalSize)})` },
  ];
  if (p.processPrompt.trim()) {
    items.push({ label: "Processar com prompt", value: p.keepOriginals ? "Sim — manter originais" : "Sim — substituir originais" });
  }
  if (p.csvApps.length > 0) {
    items.push({ label: "CSV como tabelas de dados", value: `${p.csvApps.length} arquivo(s) serão analisados pelo agente` });
  }
  if (p.exportFormat && p.exportMode === "conversations") {
    items.push({
      label: "Conversas",
      value: `${p.exportFormat.conversation_count} do ${SOURCE_LABELS[p.exportFormat.format] || p.exportFormat.format}`,
    });
  }
  items.push({ label: "Destino", value: p.destDir ? `vault/${p.destDir}/` : "vault/" });
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">Pronto para importar</div>
      <dl className="ax-imp-dl">
        {items.map((it) => (
          <div key={it.label} className="ax-imp-dl-row">
            <dt>{it.label}</dt>
            <dd>{it.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
