// "Sugerir valores": consulta o catálogo público (via gateway) só no clique
// e lista até 5 modelos parecidos. Escolher um devolve a sugestão ao diálogo,
// que a aplica como RASCUNHO — este componente nunca salva nada.

import { useRef, useState } from "react";
import { Button } from "../Button";
import { ApiError } from "../../api";
import { suggestModelValues, type SuggestMatch, type SuggestResult } from "../../apiModels";
import { summarizeMatch } from "./modelDraft";

type View =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "result"; res: SuggestResult }
  | { kind: "error"; msg: string };

export function SuggestValues({
  query,
  onApply,
}: {
  query: string;
  onApply: (m: SuggestMatch, res: SuggestResult) => void;
}) {
  const [view, setView] = useState<View>({ kind: "idle" });
  const [unsupported, setUnsupported] = useState(false);
  const seq = useRef(0);
  const q = query.trim();

  async function run() {
    const my = ++seq.current;
    setView({ kind: "loading" });
    try {
      const res = await suggestModelValues(q, 5);
      if (my !== seq.current) return;
      setView({ kind: "result", res });
    } catch (e) {
      if (my !== seq.current) return;
      if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
        setUnsupported(true);
        setView({ kind: "idle" });
      } else {
        setView({ kind: "error", msg: "catálogo indisponível — tente de novo mais tarde" });
      }
    }
  }

  const disabledReason = unsupported
    ? "Este gateway ainda não oferece sugestões de valores."
    : q === ""
      ? "Escolha o modelo no provedor ou digite o nome para sugerir."
      : "";

  let body: React.ReactNode = null;
  if (view.kind === "loading") body = <p className="model-field-hint">consultando o catálogo…</p>;
  else if (view.kind === "error") body = <p className="model-field-hint">{view.msg}</p>;
  else if (view.kind === "result") {
    const { res } = view;
    if (res.error === "disabled") {
      body = <p className="model-field-hint">Sugestões desativadas neste gateway.</p>;
    } else if (res.error && res.matches.length === 0) {
      body = (
        <p className="model-field-hint">
          catálogo indisponível{res.stale ? " (sem dados em cache recentes)" : ""}
        </p>
      );
    } else if (res.matches.length === 0) {
      body = <p className="model-field-hint">nenhum modelo parecido no catálogo</p>;
    } else {
      body = (
        <>
          {(res.stale || res.error) && (
            <p className="model-field-hint">
              catálogo indisponível — mostrando dados em cache, possivelmente desatualizados
            </p>
          )}
          <ul className="suggest-list">
            {res.matches.map((m) => (
              <li key={`${m.source}:${m.id}`}>
                <button type="button" className="suggest-item" onClick={() => {
                  onApply(m, res);
                  setView({ kind: "idle" });
                }}>
                  <span className="suggest-item-head">
                    <strong>{m.name}</strong>
                    <span className="suggest-item-id">{m.id}</span>
                    <span className="suggest-item-score">{Math.round(m.score * 100)}%</span>
                  </span>
                  <span className="suggest-item-sum">{summarizeMatch(m)}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      );
    }
  }

  return (
    <div className="model-field model-span-2 suggest-box">
      <div className="suggest-bar">
        <Button
          variant="secondary"
          size="compact"
          disabled={unsupported || q === "" || view.kind === "loading"}
          loading={view.kind === "loading"}
          title={disabledReason || undefined}
          onClick={() => void run()}
        >
          SUGERIR VALORES
        </Button>
        <span className="model-field-hint">
          {disabledReason ||
            "Preenche preços, contexto, visão e níveis de raciocínio a partir de um catálogo público — como rascunho, sem salvar."}
        </span>
        {view.kind === "result" && (
          <button type="button" className="linklike" onClick={() => setView({ kind: "idle" })}>
            fechar
          </button>
        )}
      </div>
      {body}
    </div>
  );
}
