// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Apps — bases de dados (tabelas) do vault. Grade de apps → painel do app
 * (DashboardView) → tabela (DataTableView), mais o diagrama ER. A seleção vive
 * no hash: `#/apps/<pasta>` e `#/apps/<pasta>/<caminho da tabela>` (cada
 * segmento com encodeURIComponent), para que recarregar e voltar funcionem.
 */
import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { ArrowLeft, Database } from "lucide-react";
import { listDatabases, type DatabaseSummary } from "../components/apps/api/datatable";
import { useVaultEvents } from "../hooks/useVaultEvents";
import { useT, errorMessage } from "../i18n";
import "../styles/apps.css";

const DashboardView = lazy(() => import("../components/apps/dashboard/DashboardView"));
const DataTableView = lazy(() => import("../components/apps/table/DataTableView"));
const ErDiagram = lazy(() => import("../components/apps/schema/ErDiagram"));

const PREFIX = "#/apps";

interface Route { folder: string | null; table: string | null }

function parseHash(): Route {
  const h = window.location.hash;
  if (h !== PREFIX && !h.startsWith(`${PREFIX}/`)) return { folder: null, table: null };
  const [folder, table] = h.slice(PREFIX.length + 1).split("/");
  try {
    return {
      folder: folder ? decodeURIComponent(folder) : null,
      table: folder && table ? decodeURIComponent(table) : null,
    };
  } catch {
    return { folder: null, table: null };
  }
}

function hashFor({ folder, table }: Route): string {
  if (folder === null) return PREFIX;
  const base = `${PREFIX}/${encodeURIComponent(folder)}`;
  return table ? `${base}/${encodeURIComponent(table)}` : base;
}

export default function Apps({ onOpenInVault }: {
  /** Abre um caminho do vault na tela Vault (ex.: nota ligada a um app). */
  onOpenInVault?: (path: string) => void;
} = {}) {
  const { t } = useT();
  const [route, setRoute] = useState<Route>(parseHash);
  const [diagramFolder, setDiagramFolder] = useState<string | null>(null);
  const [databases, setDatabases] = useState<DatabaseSummary[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(() => {
    listDatabases()
      .then((r) => { setDatabases(r.databases); setError(""); })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoaded(true));
  }, []);
  useEffect(refresh, [refresh]);
  useVaultEvents((ev) => {
    if (ev.type === "vault.indexed" || ev.type === "vault.removed") refresh();
  });

  // Hash → estado (botão voltar, links diretos).
  useEffect(() => {
    const onHash = () => { setRoute(parseHash()); setDiagramFolder(null); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Ao sair da tela, não deixa um #/apps/... órfão (um reload cairia aqui).
  useEffect(() => () => {
    if (window.location.hash.startsWith(PREFIX)) {
      history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  }, []);

  // Estado local → hash. Mudar o hash dispara `hashchange`, que atualiza `route`.
  const go = useCallback((next: Route) => {
    const h = hashFor(next);
    if (window.location.hash === h) { setRoute(next); setDiagramFolder(null); }
    else window.location.hash = h;
  }, []);

  const { folder, table } = route;

  const openTable = (path: string) => {
    const parent = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
    go({ folder: parent && parent !== folder ? parent : folder, table: path });
  };

  let content: React.ReactNode;
  if (diagramFolder !== null) {
    content = (
      <Level back={t("apps.nav.backToApp")} onBack={() => setDiagramFolder(null)}>
        <ErDiagram folder={diagramFolder} />
      </Level>
    );
  } else if (folder !== null && table) {
    content = (
      <Level back={t("apps.nav.backToDashboard")} onBack={() => go({ folder, table: null })}>
        <DataTableView key={table} path={table} onOpenTable={openTable} />
      </Level>
    );
  } else if (folder !== null) {
    content = (
      <Level back={t("apps.nav.allApps")} onBack={() => go({ folder: null, table: null })}>
        <DashboardView
          key={folder}
          folder={folder}
          onOpenTable={openTable}
          onShowSchema={(f) => setDiagramFolder(f)}
          onDeleted={() => { go({ folder: null, table: null }); refresh(); }}
          onOpenVaultPath={onOpenInVault}
        />
      </Level>
    );
  } else {
    content = (
      <div className="ax-wrap">
        <div className="ax-head">
          <h2 className="ax-title">{t("apps.title")}</h2>
          <p className="ax-sub">{t("apps.subtitle")}</p>
        </div>
        <div className="ax-body">
          {error && <div className="banner ax-banner" role="alert">{error}</div>}
          {!loaded && !error && <p className="ax-note">{t("common.loading")}</p>}
          {loaded && !error && databases.length === 0 && (
            <div className="ax-empty">
              <Database size={26} />
              <p>{t("apps.empty.title")}</p>
              <p className="ax-note">{t("apps.empty.hint")}</p>
            </div>
          )}
          {databases.length > 0 && (
            <div className="ax-grid">
              {databases.map((db) => (
                <button key={db.folder} className="ax-card" onClick={() => go({ folder: db.folder, table: null })}>
                  <span className="ax-card-icon" aria-hidden="true">{db.icon || (db.title || db.folder).charAt(0).toUpperCase()}</span>
                  <span className="ax-card-title">{db.title || db.folder}</span>
                  <span className="ax-card-meta">
                    {db.table_count} {db.table_count === 1 ? "tabela" : "tabelas"}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }
  return <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>{content}</Suspense>;
}

function Level({ back, onBack, children }: { back: string; onBack: () => void; children: React.ReactNode }) {
  return (
    <div className="ax-wrap">
      <div className="ax-strip">
        <button className="ax-back" onClick={onBack}><ArrowLeft size={14} /> {back}</button>
      </div>
      <div className="ax-level">{children}</div>
    </div>
  );
}
