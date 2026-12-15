// "Modelos por tipo" — UMA linha por estratégia, no lugar do antigo Router.
//
// A estratégia automatic vive no router_config (heurística de complexidade)
// e as explícitas (economy/balanced/performance/local) na tabela
// model_strategies — a UI apresenta as duas fontes como UMA tabela de
// configuração. Linha clicável abre o diálogo da estratégia (zero edição
// inline): automatic salva via PUT /admin/router; explícitas via
// PUT /admin/strategies/{id}.
//
// "Somente local" é restrição de privacidade, não preferência: modelo e
// fallback têm que pertencer a provedor local=1 e a estratégia NUNCA cai
// para a nuvem — sem config válida o envio falha 503 strategy_unconfigured
// (o banner do chat explica). Em gateway sem /admin/strategies ainda, a
// automatic continua configurável pela fonte original (GET/PUT /admin/router).

import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../../api";
import {
  ALL_STRATEGIES,
  STRATEGY_HELP,
  describeModelError,
  describeStrategyModelError,
  getRouter,
  listAdminModels,
  listStrategies,
  putRouter,
  putStrategy,
  strategyLabel,
  type StrategyId,
  type StrategyRow,
} from "../../apiModels";
import { Badge, Dialog } from "../ui";
import { Button } from "../Button";
import "../../styles/models.css";

/** Status exibido: o do backend quando existe; na automatic deriva do
 * default (a router_config não carrega status no contrato). */
function statusOf(row: StrategyRow): "configured" | "missing" {
  if (row.status === "configured" || row.status === "missing") return row.status;
  return row.model ? "configured" : "missing";
}

/** Carrega a linha da estratégia; para a automatic, degrada para o router
 * (fonte original) quando /admin/strategies ainda não existe no gateway. */
async function loadStrategyRow(id: string): Promise<StrategyRow> {
  try {
    const rows = await listStrategies();
    const found = rows.find((r) => r.id === id);
    if (found) return found;
    if (id !== "automatic") throw new Error("estratégia não retornada pelo gateway");
  } catch (e) {
    if (id !== "automatic") throw e;
  }
  const cfg = await getRouter();
  return {
    id: "automatic",
    model: cfg.default_model,
    fallback: cfg.fallback_model,
    complex_enabled: cfg.complex_enabled,
    complex_model: cfg.complex_model,
    source: "router_config",
    status: null,
    mode: null,
    preview_model: null,
  };
}

export default function StrategiesSection() {
  const [rows, setRows] = useState<StrategyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        setRows(await listStrategies());
        setError("");
      } catch (e) {
        setError(
          e instanceof ApiError && e.status === 404
            ? "A tabela de estratégias ainda não existe neste gateway — a estratégia Auto segue configurável pelo roteador."
            : describeModelError(e),
        );
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Ordem canônica; ids desconhecidos (futuras estratégias) vão ao fim.
  const ordered = useMemo(() => {
    const byId = new Map(rows.map((r) => [r.id, r]));
    const known = ALL_STRATEGIES.filter((id) => byId.has(id)).map((id) => byId.get(id) as StrategyRow);
    const unknown = rows.filter((r) => !ALL_STRATEGIES.includes(r.id as StrategyId));
    return [...known, ...unknown];
  }, [rows]);

  return (
    <section className="wide">
      <h2>Modelos por tipo</h2>
      <p className="muted">
        Qual modelo atende cada tipo de pedido. Auto é dinâmico (roteador);
        Econômico, Balanceado, Desempenho e Somente local são escolhas fixas
        do admin. Clique numa linha para configurar.
      </p>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <p className="muted">carregando estratégias…</p>
      ) : ordered.length === 0 ? (
        <p className="muted">nenhuma estratégia retornada pelo gateway</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Tipo</th>
              <th>Modelo</th>
              <th>Fallback</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {ordered.map((row) => (
              <tr
                key={row.id}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={`Configurar estratégia ${strategyLabel(row.id)}`}
                onClick={() => setOpenId(row.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setOpenId(row.id);
                  }
                }}
              >
                <td>
                  <strong>{strategyLabel(row.id)}</strong>
                  {row.complex_enabled && (
                    <span className="muted"> · complexas: {row.complex_model ?? "ligado"}</span>
                  )}
                </td>
                <td className="muted">
                  {row.model ??
                    (row.mode === "policy" && row.preview_model
                      ? `${row.preview_model} (por política)`
                      : "—")}
                </td>
                <td className="muted">{row.fallback ?? (row.mode === "policy" ? "automático" : "—")}</td>
                <td>
                  {row.mode === "policy" ? (
                    <Badge tone="accent">por política</Badge>
                  ) : statusOf(row) === "configured" ? (
                    <Badge tone="success">configurado</Badge>
                  ) : (
                    <Badge tone="warning">faltando</Badge>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <StrategyDialog
        open={openId !== null}
        strategyId={openId}
        onClose={() => setOpenId(null)}
        onSaved={() => void refresh()}
      />
    </section>
  );
}

/* ---- diálogo por estratégia ------------------------------------------------ */

type Draft = {
  model: string; // "" = nenhum
  fallback: string; // "" = nenhum
  complex_enabled: boolean;
  complex_model: string; // "" = nenhum
};

function draftFrom(row: StrategyRow): Draft {
  return {
    model: row.model ?? "",
    fallback: row.fallback ?? "",
    complex_enabled: row.complex_enabled ?? false,
    complex_model: row.complex_model ?? "",
  };
}

/** Opções dos selects: modelos habilitados + o valor atual (se saiu da
 * lista, aparece marcado — salvar vai falhar 400 com o motivo claro). */
function modelOptions(current: string | null, enabled: string[]): { value: string; label: string }[] {
  const items = enabled.map((n) => ({ value: n, label: n }));
  if (current && !enabled.includes(current)) {
    items.push({ value: current, label: `${current} (desabilitado — escolha outro)` });
  }
  return items;
}

function StrategyDialog({
  open,
  strategyId,
  onClose,
  onSaved,
}: {
  open: boolean;
  strategyId: string | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const isAutomatic = strategyId === "automatic";
  const [row, setRow] = useState<StrategyRow | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [enabledModels, setEnabledModels] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !strategyId) return;
    setError("");
    setDraft(null);
    setRow(null);
    Promise.all([loadStrategyRow(strategyId), listAdminModels()])
      .then(([r, models]) => {
        setRow(r);
        setDraft(draftFrom(r));
        setEnabledModels(models.filter((m) => m.enabled).map((m) => m.name));
      })
      .catch((e) => setError(describeModelError(e)));
  }, [open, strategyId]);

  const explicitOk = !!draft?.model; // explícitas exigem modelo
  const complexOk = !draft?.complex_enabled || !!draft?.complex_model;
  const canSave = !!draft && (isAutomatic ? complexOk : explicitOk) && !saving;

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
  }

  async function save() {
    if (!draft || !strategyId || !canSave) return;
    setSaving(true);
    setError("");
    try {
      if (isAutomatic) {
        await putRouter({
          default_model: draft.model || null,
          fallback_model: draft.fallback || null,
          complex_enabled: draft.complex_enabled,
          complex_model: draft.complex_model || null,
        });
      } else {
        await putStrategy(strategyId, { model: draft.model, fallback: draft.fallback || null });
      }
      onSaved();
      onClose();
    } catch (e) {
      setError(describeStrategyModelError(e));
    } finally {
      setSaving(false);
    }
  }

  const help = strategyId ? (STRATEGY_HELP as Record<string, string>)[strategyId] : "";

  return (
    <Dialog
      open={open}
      title={strategyId ? `Estratégia — ${strategyLabel(strategyId)}` : "Estratégia"}
      onClose={onClose}
      wide
      actions={
        <>
          <Button variant="secondary" onClick={onClose}>
            Fechar
          </Button>
          <Button variant="primary" onClick={() => void save()} disabled={!canSave} loading={saving}>
            Salvar
          </Button>
        </>
      }
    >
      {error && <div className="banner">{error}</div>}
      {help && <p className="muted settings-help">{help}</p>}
      {strategyId === "local" && (
        <p className="model-field-hint">
          Modelo e fallback têm que pertencer a provedores locais (flag “local”
          no provedor). Sem configuração válida o envio falha com erro claro —{" "}
          <strong>nunca cai para a nuvem</strong>.
        </p>
      )}

      {!draft ? (
        <p className="muted">carregando…</p>
      ) : (
        <div className="router-selects">
          <label className="model-field">
            <span>{isAutomatic ? "Modelo padrão" : "Modelo"}</span>
            <select value={draft.model} onChange={(e) => set("model", e.target.value)}>
              {isAutomatic && <option value="">(nenhum)</option>}
              {modelOptions(row?.model ?? null, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              {isAutomatic
                ? "Usado por todo pedido sem model — sem default, esses pedidos falham."
                : "Escolha fixa do admin para este tipo de pedido."}
            </p>
          </label>
          <label className="model-field">
            <span>Fallback</span>
            <select value={draft.fallback} onChange={(e) => set("fallback", e.target.value)}>
              <option value="">(nenhum)</option>
              {modelOptions(row?.fallback ?? null, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              UMA retry única — só falha de transporte/5xx e enquanto nada
              chegou ao cliente (antes do primeiro chunk).
            </p>
          </label>
          {isAutomatic && (
            <>
              <label className="model-field">
                <span>Modelo complexo</span>
                <select
                  value={draft.complex_model}
                  disabled={!draft.complex_enabled}
                  onChange={(e) => set("complex_model", e.target.value)}
                >
                  <option value="">(nenhum)</option>
                  {modelOptions(row?.complex_model ?? null, enabledModels).map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="model-field">
                <span>Tarefas complexas</span>
                <label className="model-flags" style={{ margin: 0 }}>
                  <input
                    type="checkbox"
                    checked={draft.complex_enabled}
                    onChange={(e) => set("complex_enabled", e.target.checked)}
                  />
                  rotear tarefas complexas
                </label>
                <p className="model-field-hint">
                  Heurística local (sem LLM): código, pedido de análise ou
                  prompt longo (&gt; ~2000 caracteres) ⇒ modelo complexo.
                </p>
              </div>
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}
