import { lazy, Suspense } from "react";
import "../components/graph/graph.css";
import "../styles/mente.css";
import { useT } from "../i18n";

// O grafo só baixa quando a tela é aberta.
const KnowledgeGraph = lazy(() => import("../components/graph/KnowledgeGraph"));

/** Cérebro = somente o GraphRAG (grafo de conhecimento). */
export default function Mente({ onOpenInVault }: { onOpenInVault?: (path: string) => void }) {
  const { t } = useT();
  return (
    <div className="mente">
      <div className="mente-body">
        <Suspense fallback={<p className="ax-note ax-loading">{t("mind.loading")}</p>}>
          <KnowledgeGraph onOpenInVault={onOpenInVault} />
        </Suspense>
      </div>
    </div>
  );
}
