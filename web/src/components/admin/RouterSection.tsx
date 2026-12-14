// Router por complexidade — um cartão resumo que abre UM diálogo wide de
// configuração (GET/PUT /admin/router).
//
// Semântica do backend (llm_proxy.py): pedidos SEM model (ou com "auto")
// passam pelo roteador — ligado, a heurística local (código, análise, prompt
// longo) escolhe entre o modelo complexo e o default; desligado, tudo vai ao
// default. Modelo explícito nunca é re-roteado. O fallback vale para UMA
// retry, só em falha de transporte/5xx e somente antes do primeiro chunk.

import { useEffect, useMemo, useState } from "react";
import { Brain } from "lucide-react";
import { Dialog } from "../ui";
import { Button } from "../Button";
import {
  describeModelError,
  getRouter,
  listAdminModels,
  putRouter,
  type RouterConfig,
} from "../../apiModels";
import "../../styles/models.css";

type RouterDraft = {
  default_model: string; // "" = nenhum
  fallback_model: string; // "" = nenhum
  complex_enabled: boolean;
  complex_model: string; // "" = nenhum
};

function draftFrom(cfg: RouterConfig): RouterDraft {
  return {
    default_model: cfg.default_model ?? "",
    fallback_model: cfg.fallback_model ?? "",
    complex_enabled: cfg.complex_enabled,
    complex_model: cfg.complex_model ?? "",
  };
}

/** Opções dos selects: modelos habilitados + o valor atual (se saiu da
 * lista, aparece marcado — salvar vai falhar 409 com o motivo claro). */
function modelOptions(current: string | null, enabled: string[]): { value: string; label: string }[] {
  const items = enabled.map((n) => ({ value: n, label: n }));
  if (current && !enabled.includes(current)) {
    items.push({ value: current, label: `${current} (desabilitado — escolha outro)` });
  }
  return items;
}

export default function RouterSection() {
  const [summary, setSummary] = useState<RouterConfig | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);

  const refresh = useMemo(
    () => async () => {
      try {
        setSummary(await getRouter());
        setError("");
      } catch (e) {
        setError(describeModelError(e));
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  return (
    <section className="wide">
      <h2>Router</h2>
      {error && <div className="banner">{error}</div>}
      <button
        type="button"
        className="router-card"
        onClick={() => setOpen(true)}
        aria-label="Configurar roteamento de modelos"
      >
        <div className="router-card-head">
          <Brain size={15} />
          <strong>Roteamento por complexidade</strong>
          <span className="router-card-hint">clique para configurar</span>
        </div>
        <div className="router-card-body muted">
          {summary ? (
            <>
              default: <strong>{summary.default_model ?? "—"}</strong> · fallback:{" "}
              <strong>{summary.fallback_model ?? "—"}</strong> · tarefas complexas:{" "}
              <strong>{summary.complex_enabled ? (summary.complex_model ?? "ligado") : "desligado"}</strong>
            </>
          ) : (
            "carregando…"
          )}
        </div>
      </button>

      <RouterDialog
        open={open}
        onClose={() => setOpen(false)}
        onSaved={(cfg) => setSummary(cfg)}
      />
    </section>
  );
}

function RouterDialog({
  open,
  onClose,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (cfg: RouterConfig) => void;
}) {
  const [draft, setDraft] = useState<RouterDraft | null>(null);
  const [enabledModels, setEnabledModels] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setError("");
    Promise.all([getRouter(), listAdminModels()])
      .then(([cfg, rows]) => {
        setDraft(draftFrom(cfg));
        setEnabledModels(rows.filter((r) => r.enabled).map((r) => r.name));
      })
      .catch((e) => setError(describeModelError(e)));
  }, [open]);

  const complexOk = !draft?.complex_enabled || !!draft?.complex_model;

  async function save() {
    if (!draft || !complexOk) return;
    setSaving(true);
    setError("");
    try {
      const cfg = await putRouter({
        default_model: draft.default_model || null,
        fallback_model: draft.fallback_model || null,
        complex_enabled: draft.complex_enabled,
        complex_model: draft.complex_model || null,
      });
      onSaved(cfg);
      onClose();
    } catch (e) {
      setError(describeModelError(e));
    } finally {
      setSaving(false);
    }
  }

  function set<K extends keyof RouterDraft>(key: K, value: RouterDraft[K]) {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
  }

  return (
    <Dialog
      open={open}
      title="Roteamento de modelos"
      onClose={onClose}
      wide
      actions={
        <>
          <Button variant="secondary" onClick={onClose}>
            Fechar
          </Button>
          <Button variant="primary" onClick={() => void save()} disabled={!complexOk} loading={saving}>
            Salvar
          </Button>
        </>
      }
    >
      {error && <div className="banner">{error}</div>}
      <p className="muted settings-help">
        O roteador atua quando o pedido NÃO traz um modelo (ou traz "auto"): sem
        roteamento, tudo vai ao modelo default; ligado, pedidos com cara de
        código/análise/prompt longo vão ao modelo complexo. Um modelo escolhido
        explicitamente no chat nunca é re-roteado.
      </p>

      {!draft ? (
        <p className="muted">carregando…</p>
      ) : (
        <div className="router-selects">
          <label className="model-field">
            <span>Modelo default</span>
            <select
              value={draft.default_model}
              onChange={(e) => set("default_model", e.target.value)}
            >
              <option value="">(nenhum)</option>
              {modelOptions(draft.default_model, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              Usado por todo pedido sem model — sem default, esses pedidos falham.
            </p>
          </label>
          <label className="model-field">
            <span>Modelo fallback</span>
            <select
              value={draft.fallback_model}
              onChange={(e) => set("fallback_model", e.target.value)}
            >
              <option value="">(nenhum)</option>
              {modelOptions(draft.fallback_model, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              UMA retry única — só falha de transporte/5xx e enquanto nada chegou
              ao cliente (antes do primeiro chunk). Depois do primeiro chunk não
              há retry.
            </p>
          </label>
          <label className="model-field">
            <span>Modelo complexo</span>
            <select
              value={draft.complex_model}
              disabled={!draft.complex_enabled}
              onChange={(e) => set("complex_model", e.target.value)}
            >
              <option value="">(nenhum)</option>
              {modelOptions(draft.complex_model, enabledModels).map((o) => (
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
              Heurística local (sem LLM): código, pedido de análise ou prompt
              longo (&gt; ~2000 caracteres) ⇒ modelo complexo.
            </p>
          </div>
        </div>
      )}
    </Dialog>
  );
}
