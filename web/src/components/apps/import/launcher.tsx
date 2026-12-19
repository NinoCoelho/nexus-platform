// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * useImportFlow — ponto de entrada da importação para a tela do Vault.
 * `pickFiles` abre o seletor (zip, arquivos ou pasta); `handleDrop` trata um
 * drop na árvore. `modal` deve ser renderizado pelo chamador.
 */
import { useCallback, useState, type DragEvent, type ReactNode } from "react";
import { toast } from "../../ui";
import { t, errorMessage } from "../../../i18n";
import { uploadZipPreview, type ImportStats, type ImportTreeNode } from "../api/vault";
import ImportModal, { type ImportSource } from "./ImportModal";
import { buildTreeFromFileList, readDropEntries } from "./readDropEntries";

interface Pending {
  source: ImportSource;
  tree: ImportTreeNode[];
  stats: ImportStats;
  exportFormat: { format: string; conversation_count: number } | null;
}

const isCsv = (name: string) => /\.(csv|tsv)$/i.test(name);

function statsFromTree(tree: ImportTreeNode[]): ImportStats {
  const csvs: ImportStats["csvs"] = [];
  let total_files = 0;
  let total_size = 0;
  const walk = (nodes: ImportTreeNode[]) => {
    for (const n of nodes) {
      if (n.type === "file") {
        total_files++;
        total_size += n.size || 0;
        if (isCsv(n.name)) csvs.push({ path: n.path, name: n.name, headers: [], column_count: 0, estimated_rows: 0, size: n.size || 0 });
      }
      if (n.children) walk(n.children);
    }
  };
  walk(tree);
  return { total_files, total_size, csvs };
}

export function useImportFlow(onComplete: () => void): {
  pickFiles: () => void;
  handleDrop: (e: DragEvent) => Promise<void>;
  modal: ReactNode;
} {
  const [pending, setPending] = useState<Pending | null>(null);

  const fail = (err: unknown) =>
    toast(err instanceof Error ? t("apps.import.uploadFailedWith", { error: errorMessage(err) }) : t("apps.import.uploadFailed"), "error");

  const openZip = useCallback(async (file: File) => {
    try {
      const r = await uploadZipPreview(file);
      setPending({ source: { type: "zip", importId: r.import_id }, tree: r.tree, stats: r.stats, exportFormat: r.export_format ?? null });
    } catch (err) { fail(err); }
  }, []);

  const openDropped = useCallback((tree: ImportTreeNode[], files: Map<string, File>) => {
    if (tree.length === 0 && files.size === 0) { toast(t("apps.import.noFiles"), "error"); return; }
    setPending({ source: { type: "drop", files }, tree, stats: statsFromTree(tree), exportFormat: null });
  }, []);

  const handleDrop = useCallback(async (e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const dt = e.dataTransfer;
    if (!dt || (dt.items.length === 0 && dt.files.length === 0)) return;
    const zip = Array.from(dt.files).find((f) => f.name.toLowerCase().endsWith(".zip"));
    if (zip) { await openZip(zip); return; }
    try {
      const { tree, files } = await readDropEntries(dt);
      openDropped(tree, files);
    } catch (err) { fail(err); }
  }, [openZip, openDropped]);

  const pickFiles = useCallback(() => {
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.accept = ".zip,.md,.markdown,.txt,.csv,.tsv,.json,.pdf,.docx,.html,text/*";
    input.onchange = () => {
      const list = input.files;
      if (!list || list.length === 0) return;
      const zip = Array.from(list).find((f) => f.name.toLowerCase().endsWith(".zip"));
      if (zip) void openZip(zip);
      else {
        const { tree, files } = buildTreeFromFileList(list);
        openDropped(tree, files);
      }
    };
    input.click();
  }, [openZip, openDropped]);

  const modal = pending ? (
    <ImportModal
      source={pending.source}
      initialTree={pending.tree}
      stats={pending.stats}
      exportFormat={pending.exportFormat}
      onClose={() => setPending(null)}
      onComplete={onComplete}
    />
  ) : null;

  return { pickFiles, handleDrop, modal };
}
