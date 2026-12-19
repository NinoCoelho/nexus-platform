// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { lazy, Suspense, useState } from "react";
import "../components/graph/graph.css";
import "../styles/mente.css";
import "../styles/brain.css";
import { useT } from "../i18n";
import BrainToday from "../components/brain/BrainToday";
import NoteList from "../components/brain/NoteList";

// O grafo só baixa quando a vista é aberta.
const KnowledgeGraph = lazy(() => import("../components/graph/KnowledgeGraph"));

type View = "today" | "memories" | "knowledge";

/** Cérebro = janela da memória do agente: o que ele aprendeu, lembra e sabe.
 *  Sugestões (skills do dream etc.) NÃO moram aqui. */
export default function Mente({ onOpenInVault }: { onOpenInVault?: (path: string) => void }) {
  const { t } = useT();
  const [view, setView] = useState<View>("today");
  const tabs: View[] = ["today", "memories", "knowledge"];
  return (
    <div className="mente">
      <div className="mente-head">
        <div className="mente-tabs" role="tablist">
          {tabs.map((v) => (
            <button key={v} role="tab" aria-selected={view === v} className={`mente-tab ${view === v ? "on" : ""}`} onClick={() => setView(v)}>
              {t(`brain.tab.${v}`)}
            </button>
          ))}
        </div>
      </div>
      <div className="mente-body">
        {view === "today" && <div className="mente-scroll"><BrainToday onOpenInVault={onOpenInVault} onGoKnowledge={() => setView("knowledge")} /></div>}
        {view === "memories" && <div className="mente-scroll"><div className="bn-page"><NoteList kind="memory" searchable onOpenInVault={onOpenInVault} /></div></div>}
        {view === "knowledge" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("mind.loading")}</p>}>
            <KnowledgeGraph onOpenInVault={onOpenInVault} />
          </Suspense>
        )}
      </div>
    </div>
  );
}
