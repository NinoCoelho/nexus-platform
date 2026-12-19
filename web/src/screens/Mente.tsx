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

// The graph is only downloaded when the view is opened.
const KnowledgeGraph = lazy(() => import("../components/graph/KnowledgeGraph"));

type View = "today" | "memories" | "knowledge";

/** Brain = window into the agent's memory: what it learned, remembers and knows.
 *  Suggestions (dream skills etc.) do NOT live here. */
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
