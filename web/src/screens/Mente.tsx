import { lazy, Suspense, useState } from "react";
import PushPanel from "../components/mind/PushPanel";
import HeartbeatPanel from "../components/heartbeat/HeartbeatPanel";
import DreamPanel from "../components/dream/DreamPanel";
import "../components/graph/graph.css";
import "../styles/mente.css";
import { useT } from "../i18n";

// O grafo (simulação + SVG) só baixa quando a aba é aberta.
const KnowledgeGraph = lazy(() => import("../components/graph/KnowledgeGraph"));
const AgentGraph = lazy(() => import("../components/graph/AgentGraph"));

type Tab = "knowledge" | "agents" | "heartbeat" | "dream" | "push";
const TABS: { id: Tab; labelKey: "mind.tab.knowledge" | "mind.tab.agents" | "mind.tab.heartbeat" | "mind.tab.dream" | "mind.tab.push" }[] = [
  { id: "knowledge", labelKey: "mind.tab.knowledge" },
  { id: "agents", labelKey: "mind.tab.agents" },
  { id: "heartbeat", labelKey: "mind.tab.heartbeat" },
  { id: "dream", labelKey: "mind.tab.dream" },
  { id: "push", labelKey: "mind.tab.push" },
];
const TAB_KEY = "nxp_mente_tab";

export default function Mente({ onOpenInVault }: { onOpenInVault?: (path: string) => void }) {
  const { t } = useT();
  const [tab, setTab] = useState<Tab>(() => {
    const saved = localStorage.getItem(TAB_KEY) as Tab | null;
    return TABS.some((x) => x.id === saved) ? (saved as Tab) : "knowledge";
  });
  const pick = (id: Tab) => { setTab(id); localStorage.setItem(TAB_KEY, id); };

  return (
    <div className="mente">
      <header className="mente-head">
        <h2 className="mente-title">{t("mind.title")}</h2>
        <div className="mente-tabs" role="tablist">
          {TABS.map((x) => (
            <button key={x.id} role="tab" aria-selected={tab === x.id} className={`mente-tab ${tab === x.id ? "on" : ""}`} onClick={() => pick(x.id)}>
              {t(x.labelKey)}
            </button>
          ))}
        </div>
      </header>
      <div className="mente-body">
        <Suspense fallback={<p className="ax-note ax-loading">{t("mind.loading")}</p>}>
          {tab === "knowledge" && <KnowledgeGraph onOpenInVault={onOpenInVault} />}
          {tab === "agents" && <AgentGraph />}
        </Suspense>
        {tab === "heartbeat" && <div className="mente-scroll"><HeartbeatPanel /></div>}
        {tab === "dream" && <div className="mente-scroll"><DreamPanel /></div>}
        {tab === "push" && <div className="mente-scroll"><PushPanel /></div>}
      </div>
    </div>
  );
}
