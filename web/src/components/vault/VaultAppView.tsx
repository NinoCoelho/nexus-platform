// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * VaultAppView — a visualização "de verdade" de um arquivo do vault: board,
 * tabela, calendário, dashboard de base ou CSV. Usado pelo Vault e pelo popup
 * do chat, para o mesmo arquivo abrir igual nos dois lugares.
 */
import { lazy, Suspense, useState } from "react";
import { BoardView } from "../kanban/BoardView";
import CsvEditor from "../apps/csv/CsvEditor";
import DataTableView from "../apps/table/DataTableView";
import Calendar from "../../screens/Calendar";
import { useT } from "../../i18n";
import type { VaultKind } from "./kind";

const DashboardView = lazy(() => import("../apps/dashboard/DashboardView"));
const ErDiagram = lazy(() => import("../apps/schema/ErDiagram"));

export default function VaultAppView({ kind, path, onNavigate, onClose, onGone, onOpenVaultPath }: {
  kind: VaultKind;
  path: string;
  /** Abrir outro arquivo (tabela relacionada, board movido…). */
  onNavigate: (path: string) => void;
  /** "Voltar": quem hospeda fecha/limpa a seleção. */
  onClose: () => void;
  /** O arquivo foi apagado. */
  onGone: () => void;
  onOpenVaultPath?: (path: string) => void;
}) {
  const { t } = useT();
  const [diagram, setDiagram] = useState<string | null>(null);
  const loading = <p className="vault-preview-loading">{t("chat.vault.loading")}</p>;

  if (kind === "kanban") return <BoardView key={path} path={path} onBack={onClose} onGone={onGone} onMoved={onNavigate} />;
  if (kind === "datatable") return <DataTableView key={path} path={path} onOpenTable={onNavigate} onBack={onClose} />;
  if (kind === "csv") return <CsvEditor key={path} path={path} />;
  if (kind === "calendar") return <Calendar key={path} onlyPath={path} />;
  if (kind === "dashboard") {
    const folder = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
    return (
      <Suspense fallback={loading}>
        {diagram !== null ? (
          <div>
            <button type="button" className="link" onClick={() => setDiagram(null)}>← {t("apps.nav.backToApp")}</button>
            <ErDiagram folder={diagram} />
          </div>
        ) : (
          <DashboardView
            key={folder}
            folder={folder}
            onOpenTable={onNavigate}
            onShowSchema={setDiagram}
            onDeleted={onGone}
            onOpenVaultPath={onOpenVaultPath ?? onNavigate}
          />
        )}
      </Suspense>
    );
  }
  return null;
}
