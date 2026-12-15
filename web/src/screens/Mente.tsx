import { lazy, Suspense, useState } from "react";
import PushPanel from "../components/mind/PushPanel";
import HeartbeatPanel from "../components/heartbeat/HeartbeatPanel";
import DreamPanel from "../components/dream/DreamPanel";
import "../components/graph/graph.css";
import "../styles/mente.css";

// O grafo (simulação + SVG) só baixa quando a aba é aberta.
const KnowledgeGraph = lazy(() => import("../components/graph/KnowledgeGraph"));
const AgentGraph = lazy(() => import("../components/graph/AgentGraph"));

type Tab = "knowledge" | "agents" | "heartbeat" | "dream" | "push";
const TABS: { id: Tab; label: string }[] = [
  { id: "knowledge", label: "Conhecimento" },
  { id: "agents", label: "Agentes" },
  { id: "heartbeat", label: "Heartbeat" },
  { id: "dream", label: "Sonhos" },
  { id: "push", label: "Alertas" },
];
const TAB_KEY = "nxp_mente_tab";

export default function Mente({ onOpenInVault }: { onOpenInVault?: (path: string) => void }) {
  const [tab, setTab] = useState<Tab>(() => {
    const saved = localStorage.getItem(TAB_KEY) as Tab | null;
    return TABS.some((t) => t.id === saved) ? (saved as Tab) : "knowledge";
  });
  const pick = (t: Tab) => { setTab(t); localStorage.setItem(TAB_KEY, t); };

  return (
    <div className="mente">
      <header className="mente-head">
        <h2 className="mente-title">Cérebro</h2>
        <div className="mente-tabs" role="tablist">
          {TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} className={`mente-tab ${tab === t.id ? "on" : ""}`} onClick={() => pick(t.id)}>
              {t.label}
            </button>
          ))}
        </div>
      </header>
      <div className="mente-body">
        <Suspense fallback={<p className="ax-note ax-loading">Carregando…</p>}>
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
