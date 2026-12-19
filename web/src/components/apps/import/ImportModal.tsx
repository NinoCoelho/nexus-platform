// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * ImportModal — assistente de importação para o Vault (zip ou arquivos/pastas
 * soltos): seleção → formato de exportação → CSV → processamento → confirmação
 * → progresso (SSE) → revisão de CSV→app → concluído.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check } from "lucide-react";
import { Button } from "../../Button";
import { Dialog, toast } from "../../ui";
import type { CsvProposal, ImportOptions, ImportSseEvent, ImportStats, ImportTreeNode } from "../api/vault";
import { analyzeCsv, cancelZipImport, streamBatchImport, streamCsvMigrate, streamZipImport } from "../api/vault";
import { ConfirmStep, CsvOptionsStep, ExportFormatStep, FileSelectStep, ProcessStep } from "./steps";
import { CsvReviewPanel, ImportProgress, type ImportLogEntry } from "./progress";
import { t, useT, errorMessage } from "../../../i18n";
import "./import.css";

export type ImportSource =
  | { type: "zip"; importId: string }
  | { type: "drop"; files: Map<string, File> };

type Step =
  | "select" | "export_format" | "csv_options" | "process" | "confirm"
  | "importing" | "csv_review" | "csv_migrating" | "done";

export interface ImportModalProps {
  source: ImportSource;
  initialTree: ImportTreeNode[];
  stats: ImportStats;
  exportFormat?: { format: string; conversation_count: number } | null;
  onClose: () => void;
  onComplete: () => void;
}

function suggestDestDir(source: ImportSource, tree: ImportTreeNode[]): string {
  if (tree.length === 1 && tree[0].type === "dir") return tree[0].name.replace(/[^\w.\-]/g, "_");
  return source.type === "zip" ? "import" : "";
}

function countSelected(tree: ImportTreeNode[], checked: Set<string>): { files: number; size: number } {
  let files = 0;
  let size = 0;
  const walk = (nodes: ImportTreeNode[]) => {
    for (const n of nodes) {
      if (n.type === "file" && checked.has(n.path)) { files++; size += n.size || 0; }
      if (n.children) walk(n.children);
    }
  };
  walk(tree);
  return { files, size };
}

async function analyzeNext(
  path: string,
  source: ImportSource,
  batchId: string | undefined,
  setAnalyzing: (v: boolean) => void,
  setProposal: (p: CsvProposal | null) => void,
) {
  setAnalyzing(true);
  setProposal(null);
  try {
    const r = await analyzeCsv({
      csv_path: path,
      import_id: source.type === "zip" ? source.importId : undefined,
      batch_id: batchId,
    });
    setProposal(r.proposal);
  } catch (err) {
    toast(t("apps.import.csvAnalysisFailed", { error: errorMessage(err) }), "error");
    setProposal(null);
  } finally {
    setAnalyzing(false);
  }
}

export default function ImportModal({ source, initialTree, stats, exportFormat, onClose, onComplete }: ImportModalProps) {
  const { t } = useT();
  const [step, setStep] = useState<Step>("select");
  const [checkedPaths, setCheckedPaths] = useState<Set<string>>(() => {
    const all = new Set<string>();
    const collect = (nodes: ImportTreeNode[]) => { for (const n of nodes) { all.add(n.path); if (n.children) collect(n.children); } };
    collect(initialTree);
    return all;
  });
  const [exportMode, setExportMode] = useState<"conversations" | "raw">("conversations");
  const [csvModes, setCsvModes] = useState<Record<string, "as_is" | "app">>(() =>
    Object.fromEntries(stats.csvs.map((c) => [c.path, "as_is" as const])));
  const [processPrompt, setProcessPrompt] = useState("");
  const [keepOriginals, setKeepOriginals] = useState(true);
  const [destDir, setDestDir] = useState(() => suggestDestDir(source, initialTree));
  const [log, setLog] = useState<ImportLogEntry[]>([]);
  const [importStats, setImportStats] = useState<{ imported: number; processed: number; errors: number } | null>(null);
  const [csvApps, setCsvApps] = useState<string[]>([]);
  const [csvProposal, setCsvProposal] = useState<CsvProposal | null>(null);
  const [csvAnalyzing, setCsvAnalyzing] = useState(false);
  const [batchId, setBatchId] = useState<string | undefined>();
  const abortRef = useRef<AbortController | null>(null);

  const hasExport = !!exportFormat;
  const selectedFiles = useMemo(() => countSelected(initialTree, checkedPaths), [initialTree, checkedPaths]);
  const selectedCsvs = useMemo(() => stats.csvs.filter((c) => checkedPaths.has(c.path)), [stats.csvs, checkedPaths]);
  const csvAppPaths = useMemo(() => selectedCsvs.filter((c) => csvModes[c.path] === "app").map((c) => c.path), [selectedCsvs, csvModes]);
  const fileCount = selectedFiles.files;
  const hasCsvStep = selectedCsvs.length > 0;

  const nextStep = () => {
    if (step === "select") setStep(hasExport ? "export_format" : hasCsvStep ? "csv_options" : "process");
    else if (step === "export_format") setStep(hasCsvStep ? "csv_options" : "process");
    else if (step === "csv_options") setStep("process");
    else if (step === "process") setStep("confirm");
  };

  const prevStep = () => {
    if (step === "export_format") setStep("select");
    else if (step === "csv_options") setStep(hasExport ? "export_format" : "select");
    else if (step === "process") setStep(hasCsvStep ? "csv_options" : hasExport ? "export_format" : "select");
    else if (step === "confirm") setStep("process");
  };

  const buildOptions = (): ImportOptions => {
    const opts: ImportOptions = { selected_paths: Array.from(checkedPaths), dest_dir: destDir, csv_options: csvModes };
    if (processPrompt.trim()) opts.process_options = { prompt: processPrompt.trim(), keep_originals: keepOriginals };
    if (exportFormat && exportMode === "conversations") {
      opts.export_options = { format: exportFormat.format, import_as: "conversations" };
    }
    return opts;
  };

  const handleImportEvent = useCallback((event: ImportSseEvent) => {
    if (event.event === "file_start") {
      setLog((prev) => [...prev, { path: event.data.path, action: event.data.action, status: "working" }]);
    } else if (event.event === "file_done") {
      setLog((prev) => prev.map((e, i) =>
        i === prev.length - 1 && e.path === event.data.path ? { ...e, status: "done" as const, size: event.data.size } : e));
    } else if (event.event === "file_error") {
      setLog((prev) => prev.map((e, i) =>
        i === prev.length - 1 && e.path === event.data.path ? { ...e, status: "error" as const, error: event.data.error } : e));
    } else if (event.event === "done") {
      setImportStats(event.data.stats);
      setCsvApps(event.data.csv_apps || []);
      if (event.data.batch_id) setBatchId(event.data.batch_id);
    }
  }, []);

  const startImport = async () => {
    setStep("importing");
    setLog([]);
    setImportStats(null);
    const abort = new AbortController();
    abortRef.current = abort;
    const opts = buildOptions();
    try {
      if (source.type === "zip") await streamZipImport(source.importId, opts, handleImportEvent, abort.signal);
      else {
        const bid = await streamBatchImport(source.files, opts, handleImportEvent, abort.signal);
        if (bid) setBatchId(bid);
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") toast(t("apps.import.failed", { error: errorMessage(err) }), "error");
    }
  };

  // Terminou o stream de importação: segue para a revisão de CSV→app ou conclui.
  useEffect(() => {
    if (step === "importing" && importStats) {
      if (csvAppPaths.length > 0 && csvApps.length > 0) {
        setStep("csv_review");
        void analyzeNext(csvApps[0], source, batchId, setCsvAnalyzing, setCsvProposal);
      } else setStep("done");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, importStats]);

  const approveCsv = async () => {
    if (!csvProposal || csvApps.length === 0) return;
    setStep("csv_migrating");
    const abort = new AbortController();
    abortRef.current = abort;
    try {
      await streamCsvMigrate(
        {
          csv_path: csvApps[0],
          import_id: source.type === "zip" ? source.importId : undefined,
          batch_id: batchId,
          dest_dir: destDir,
          approved_plan: csvProposal,
        },
        handleImportEvent,
        abort.signal,
      );
      const rest = csvApps.slice(1);
      setCsvApps(rest);
      setCsvProposal(null);
      if (rest.length === 0) setStep("done");
      else {
        setStep("csv_review");
        await analyzeNext(rest[0], source, batchId, setCsvAnalyzing, setCsvProposal);
      }
    } catch (err) {
      toast(t("apps.import.csvMigrateFailed", { error: errorMessage(err) }), "error");
      setStep("done");
    }
  };

  const busy = step === "importing" || step === "csv_review" || step === "csv_migrating";

  const cancel = () => {
    abortRef.current?.abort();
    if (source.type === "zip" && step === "importing") void cancelZipImport(source.importId);
    // Importação parcial já gravou arquivos: avisa o pai para recarregar a árvore.
    if (step === "importing" || step === "csv_migrating") onComplete();
    onClose();
  };

  const finish = () => { onComplete(); onClose(); };

  const body = (() => {
    switch (step) {
      case "select":
        return <FileSelectStep tree={initialTree} checkedPaths={checkedPaths} onCheck={setCheckedPaths} fileCount={fileCount} totalSize={selectedFiles.size} />;
      case "export_format":
        return <ExportFormatStep format={exportFormat!.format} count={exportFormat!.conversation_count} mode={exportMode} onChange={setExportMode} />;
      case "csv_options":
        return <CsvOptionsStep csvs={selectedCsvs} modes={csvModes} onChange={setCsvModes} />;
      case "process":
        return (
          <ProcessStep
            prompt={processPrompt} onPromptChange={setProcessPrompt}
            keepOriginals={keepOriginals} onKeepOriginalsChange={setKeepOriginals}
            destDir={destDir} onDestDirChange={setDestDir} fileCount={fileCount}
          />
        );
      case "confirm":
        return (
          <ConfirmStep
            fileCount={fileCount} totalSize={selectedFiles.size} processPrompt={processPrompt}
            csvApps={csvAppPaths} exportFormat={exportFormat} exportMode={exportMode}
            destDir={destDir} keepOriginals={keepOriginals}
          />
        );
      case "importing":
      case "csv_migrating":
        return <ImportProgress log={log} stats={importStats} onCancel={cancel} />;
      case "csv_review":
        return <CsvReviewPanel proposal={csvProposal} analyzing={csvAnalyzing} onApprove={() => void approveCsv()} onSkip={() => setStep("done")} />;
      case "done":
        return (
          <div className="ax-imp-stack ax-imp-center">
            <span className="ax-imp-done-icon"><Check size={22} /></span>
            <div className="ax-imp-strong">{t("apps.import.finished")}</div>
            {importStats && (
              <div className="ax-imp-muted">
                {t("apps.import.statImported", { n: importStats.imported })}
                {importStats.processed > 0 && ` · ${t("apps.import.statProcessed", { n: importStats.processed })}`}
                {importStats.errors > 0 && <span className="ax-imp-log-error"> · {t("apps.import.statErrors", { n: importStats.errors })}</span>}
              </div>
            )}
          </div>
        );
    }
  })();

  const showBack = !busy && step !== "done" && step !== "select";
  const showNext = step === "select" || step === "export_format" || step === "csv_options" || step === "process";

  return (
    <Dialog
      open
      wide
      title={t("apps.import.title")}
      // Durante a importação só o botão Cancelar encerra (Esc/clique fora não).
      onClose={() => { if (!busy) cancel(); }}
      actions={
        <>
          {showBack && <Button variant="ghost" onClick={prevStep}>{t("common.back")}</Button>}
          {showNext && <Button variant="primary" onClick={nextStep} disabled={fileCount === 0}>{t("apps.import.next")}</Button>}
          {step === "confirm" && <Button variant="primary" onClick={() => void startImport()}>{t("apps.import.import")}</Button>}
          {step === "done" && <Button variant="primary" onClick={finish}>{t("apps.dash.done")}</Button>}
          {!busy && step !== "done" && <Button variant="ghost" onClick={cancel}>{t("common.cancel")}</Button>}
        </>
      }
    >
      <div className="ax-imp-body">{body}</div>
    </Dialog>
  );
}
