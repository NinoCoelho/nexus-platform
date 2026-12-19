// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Seletor compacto de modelo para o composer do chat — menu de DOIS níveis.
//
// 1º nível: as estratégias (Auto · Econômico · Balanceado · Desempenho ·
// Somente local) + "Mais modelos…"; 2º nível: flyout com os modelos
// concretos do catálogo (GET /api/models), marcando "· padrão" no default.
// A interface continua `<ModelPicker value onChange />` — o menu de dois
// níveis é interno; o valor segue o contrato do payload do chat:
// "auto" | "strategy:<id>" | nome real. O Chat persiste em localStorage
// ("nxp-chat-model") e só inclui `model` no payload quando ≠ "auto".
//
// Degradação: se o valor salvo deixou de existir no catálogo (modelo
// removido/restrito ao grupo, ou estratégia que o gateway não conhece
// ainda), volta para "auto". Sem catálogo (rota falhou) o menu abre mesmo
// assim com as cinco estratégias fixas — escolher uma que o gateway não
// conhece produz erro claro no send, não quebra o composer.

import { useEffect, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import type { RoleDefaults } from "./chat/modes";
import {
  ALL_STRATEGIES,
  listModelCatalog,
  strategyLabel,
  strategyPickerValue,
  type ModelCatalog,
} from "../apiModels";
import { useT } from "../i18n";
import "../styles/models.css";

export const CHAT_MODEL_KEY = "nxp-chat-model";
export const AUTO_CHAT_MODEL = "auto";

/** Valor persistido do seletor — default "auto" (Storage indisponível não
 * quebra nada: o picker volta ao "auto" em memória). */
export function loadChatModel(): string {
  try {
    return localStorage.getItem(CHAT_MODEL_KEY) ?? AUTO_CHAT_MODEL;
  } catch {
    return AUTO_CHAT_MODEL;
  }
}

/** Rótulo do valor atual no gatilho compacto. */
function valueLabel(v: string): string {
  if (v === AUTO_CHAT_MODEL) return strategyLabel("automatic");
  if (v.startsWith("strategy:")) return strategyLabel(v.slice("strategy:".length));
  return v;
}

/** No modo plano o seletor vira uma matriz: cada opção tem uma célula de Plano e uma de Execução
 * (quem planeja e quem executa o plano aprovado). Auto também é escolhível nas duas. */
export type ModelMatrix = {
  plan: string;
  execute: string;
  onPlan: (model: string) => void;
  onExecute: (model: string) => void;
};

export function ModelPicker({
  value,
  onChange,
  matrix,
  onDefaults,
}: {
  value: string;
  onChange: (model: string) => void;
  matrix?: ModelMatrix;
  /** Avisa os padrões por papel do gateway quando o catálogo chega. */
  onDefaults?: (d: RoleDefaults) => void;
}) {
  const { t } = useT();
  const [catalog, setCatalog] = useState<ModelCatalog>({ strategies: [], models: [] });
  const [open, setOpen] = useState(false);
  const [showModels, setShowModels] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    listModelCatalog()
      .then((data) => {
        if (!alive) return;
        setCatalog(data);
        onDefaults?.({
          plan: data.models.find((m) => m.default_plan)?.name,
          execute: data.models.find((m) => m.default_execute)?.name,
        });
        // Valor que saiu do catálogo volta para "auto" — nome explícito ou
        // estratégia desconhecida falharia no gateway. Só decide DEPOIS do
        // fetch (um catálogo vazio em carregamento não derruba a escolha).
        if (value === AUTO_CHAT_MODEL) return;
        const knownStrategy =
          value.startsWith("strategy:") && data.strategies.includes(value.slice("strategy:".length));
        const knownModel = data.models.some((m) => m.name === value);
        const brokenStrategy =
          knownStrategy && (data.unconfigured ?? []).includes(value.slice("strategy:".length));
        if ((!knownStrategy && !knownModel) || brokenStrategy) onChange(AUTO_CHAT_MODEL);
      })
      .catch(() => {
        /* sem catálogo visível: o menu segue com as estratégias fixas */
      });
    return () => {
      alive = false;
    };
    // one-shot: valida o valor persistido contra o catálogo do primeiro mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fecha ao clicar fora ou com Escape (o flyout fecha junto com a raiz).
  useEffect(() => {
    if (!open) return;
    const close = () => {
      setOpen(false);
      setShowModels(false);
    };
    const onDoc = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const close = () => {
    setOpen(false);
    setShowModels(false);
  };
  const choose = (v: string) => {
    onChange(v);
    close();
  };

  // Estratégias do menu: o que o gateway anuncia (lista fixa no contrato);
  // sem anúncio (gateway velho / rota falhou), as cinco fixas.
  const strategies = catalog.strategies.length
    ? ALL_STRATEGIES.filter((id) => catalog.strategies.includes(id))
    : ALL_STRATEGIES;

  return (
    <div className="model-picker" ref={rootRef}>
      <button
        type="button"
        className="model-picker-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("shell.model.label")}
        title={t("shell.model.title")}
        onClick={() => {
          setOpen(!open);
          setShowModels(false);
        }}
      >
        {matrix
          ? `${valueLabel(matrix.plan)} → ${valueLabel(matrix.execute)}`
          : valueLabel(value)}
      </button>

      {open && matrix && (
        <div className="menu model-picker-menu model-matrix" role="group" aria-label={t("shell.model.matrixAria")}>
          <div className="model-matrix-row model-matrix-head">
            <span />
            <span>{t("shell.model.planCol")}</span>
            <span>{t("shell.model.execCol")}</span>
          </div>
          <div className="model-matrix-body">
            {[
              ...strategies.map((id) => ({
                v: strategyPickerValue(id),
                label: strategyLabel(id),
                off: (catalog.unconfigured ?? []).includes(id),
                plan: false,
                exec: false,
              })),
              ...catalog.models.map((m) => ({
                v: m.name,
                label: m.name,
                off: false,
                plan: !!m.default_plan,
                exec: !!m.default_execute,
              })),
            ].map((o) => (
              <div className="model-matrix-row" key={o.v}>
                <span className="model-matrix-name" title={o.label}>
                  {o.label}
                  {o.plan && <span className="model-picker-tag">{t("shell.model.planCol")}</span>}
                  {o.exec && <span className="model-picker-tag">{t("shell.model.execCol")}</span>}
                </span>
                {(["plan", "execute"] as const).map((role) => {
                  const cur = role === "plan" ? matrix.plan : matrix.execute;
                  const pick = role === "plan" ? matrix.onPlan : matrix.onExecute;
                  const label = `${o.label} · ${t(role === "plan" ? "shell.model.planCol" : "shell.model.execCol")}`;
                  return (
                    <button
                      key={role}
                      type="button"
                      role="radio"
                      aria-checked={cur === o.v}
                      aria-label={label}
                      title={o.off ? t("shell.model.noneConfigured") : label}
                      disabled={o.off}
                      className={`model-matrix-cell${cur === o.v ? " on" : ""}`}
                      onClick={() => pick(o.v)}
                    >
                      {cur === o.v ? "●" : "○"}
                    </button>
                  );
                })}
              </div>
            ))}
            {catalog.models.length === 0 && <p className="model-picker-empty">{t("shell.model.empty")}</p>}
          </div>
        </div>
      )}

      {open && !matrix && (
        <div className="menu model-picker-menu" role="menu" aria-label={t("shell.model.label")}>
          {strategies.map((id) => {
            const v = strategyPickerValue(id);
            const unavailable = (catalog.unconfigured ?? []).includes(id);
            return (
              <button
                key={id}
                type="button"
                role="menuitemradio"
                aria-checked={value === v}
                className="menu-item"
                disabled={unavailable}
                title={unavailable ? t("shell.model.noneConfigured") : undefined}
                onClick={() => choose(v)}
              >
                {value === v && (
                  <span className="model-picker-check" aria-hidden>
                    ✓
                  </span>
                )}
                {strategyLabel(id)}
                {id === "automatic" && !unavailable && (
                  <span className="model-picker-tag">{t("shell.model.default")}</span>
                )}
                {unavailable && <span className="model-picker-tag">{t("shell.model.unconfigured")}</span>}
              </button>
            );
          })}
          <div className="menu-sep" />
          <div className="model-picker-more-wrap">
            <button
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={showModels}
              className="menu-item model-picker-more"
              onClick={() => setShowModels(!showModels)}
            >
              {t("shell.model.more")}
              <ChevronRight size={14} className="model-picker-more-icon" aria-hidden />
            </button>
            {showModels && (
              <div className="menu model-picker-flyout" role="menu" aria-label={t("shell.model.moreAria")}>
                {catalog.models.length === 0 && (
                  <p className="model-picker-empty">{t("shell.model.empty")}</p>
                )}
                {catalog.models.map((m) => (
                  <button
                    key={m.name}
                    type="button"
                    role="menuitemradio"
                    aria-checked={value === m.name}
                    className="menu-item"
                    onClick={() => choose(m.name)}
                  >
                    {value === m.name && (
                      <span className="model-picker-check" aria-hidden>
                        ✓
                      </span>
                    )}
                    {m.name}
                    {m.default ? ` · ${t("shell.model.default")}` : ""}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
