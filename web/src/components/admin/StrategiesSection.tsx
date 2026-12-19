// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Models by type" — ONE row per strategy, replacing the old Router.
//
// The automatic strategy lives in router_config (complexity heuristic)
// and the explicit ones (economy/balanced/performance/local) in the
// model_strategies table — the UI presents both sources as ONE
// configuration table. A clickable row opens the strategy dialog (no inline
// editing): automatic saves via PUT /admin/router; explicit ones via
// PUT /admin/strategies/{id}.
//
// "Local only" is a privacy restriction, not a preference: model and
// fallback must belong to a local=1 provider and the strategy NEVER falls
// back to the cloud — without a valid config, sending fails with 503 strategy_unconfigured
// (the chat banner explains). On a gateway without /admin/strategies yet,
// automatic remains configurable via the original source (GET/PUT /admin/router).

import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../../api";
import { t, useT } from "../../i18n";
import {
  ALL_STRATEGIES,
  describeModelError,
  describeStrategyModelError,
  getRouter,
  listAdminModels,
  listStrategies,
  putRouter,
  putStrategy,
  strategyHelp,
  strategyLabel,
  type StrategyId,
  type StrategyRow,
} from "../../apiModels";
import { Badge, Dialog } from "../ui";
import { Button } from "../Button";
import "../../styles/models.css";

// Translated text with a <strong> fragment: the key carries the marker in place of the fragment.
const SPLIT = "\u0001";
function withStrong(text: string, strong: string) {
  const [a, b] = text.split(SPLIT);
  return (
    <>
      {a}
      <strong>{strong}</strong>
      {b}
    </>
  );
}

/** Status exibido: o do backend quando existe; na automatic deriva do
 * default (router_config carries no status in the contract). */
function statusOf(row: StrategyRow): "configured" | "missing" {
  if (row.status === "configured" || row.status === "missing") return row.status;
  return row.model ? "configured" : "missing";
}

/** Loads the strategy row; for automatic, degrades to the router
 * (original source) when /admin/strategies doesn't exist on the gateway yet. */
async function loadStrategyRow(id: string): Promise<StrategyRow> {
  try {
    const rows = await listStrategies();
    const found = rows.find((r) => r.id === id);
    if (found) return found;
    if (id !== "automatic") throw new Error(t("admin.strategies.notReturned"));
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
  const { t } = useT();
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
            ? t("admin.strategies.noTable")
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

  // Canonical order; unknown ids (future strategies) go last.
  const ordered = useMemo(() => {
    const byId = new Map(rows.map((r) => [r.id, r]));
    const known = ALL_STRATEGIES.filter((id) => byId.has(id)).map((id) => byId.get(id) as StrategyRow);
    const unknown = rows.filter((r) => !ALL_STRATEGIES.includes(r.id as StrategyId));
    return [...known, ...unknown];
  }, [rows]);

  return (
    <section className="wide">
      <h2>{t("admin.strategies.title")}</h2>
      <p className="muted">
        {t("admin.strategies.lede")}
      </p>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <p className="muted">{t("admin.strategies.loading")}</p>
      ) : ordered.length === 0 ? (
        <p className="muted">{t("admin.strategies.none")}</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("admin.strategies.col.type")}</th>
              <th>{t("admin.strategies.col.model")}</th>
              <th>{t("admin.strategies.col.fallback")}</th>
              <th>{t("admin.strategies.col.status")}</th>
            </tr>
          </thead>
          <tbody>
            {ordered.map((row) => (
              <tr
                key={row.id}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={t("admin.strategies.configureAria", { name: strategyLabel(row.id) })}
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
                    <span className="muted"> · {t("admin.strategies.complex", { model: row.complex_model ?? t("admin.strategies.on") })}</span>
                  )}
                </td>
                <td className="muted">
                  {row.model ??
                    (row.mode === "policy" && row.preview_model
                      ? t("admin.strategies.byPolicyModel", { model: row.preview_model })
                      : "—")}
                </td>
                <td className="muted">{row.fallback ?? (row.mode === "policy" ? t("admin.strategies.automatic") : "—")}</td>
                <td>
                  {row.mode === "policy" ? (
                    <Badge tone="accent">{t("admin.strategies.badge.policy")}</Badge>
                  ) : statusOf(row) === "configured" ? (
                    <Badge tone="success">{t("admin.strategies.badge.configured")}</Badge>
                  ) : (
                    <Badge tone="warning">{t("admin.strategies.badge.missing")}</Badge>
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

/* ---- per-strategy dialog ------------------------------------------------ */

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

/** Select options: enabled models + the current value (if it left the
 * list, it shows flagged — saving will fail 400 with a clear reason). */
function modelOptions(current: string | null, enabled: string[]): { value: string; label: string }[] {
  const items = enabled.map((n) => ({ value: n, label: n }));
  if (current && !enabled.includes(current)) {
    items.push({ value: current, label: t("admin.strategies.disabledOption", { name: current }) });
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
  const { t } = useT();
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

  const explicitOk = !!draft?.model; // explicit ones require a model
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

  const help = strategyId ? strategyHelp(strategyId) : "";

  return (
    <Dialog
      open={open}
      title={strategyId ? t("admin.strategies.dialogTitle", { name: strategyLabel(strategyId) }) : t("admin.strategies.dialogTitleBare")}
      onClose={onClose}
      wide
      actions={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("common.close")}
          </Button>
          <Button variant="primary" onClick={() => void save()} disabled={!canSave} loading={saving}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      {error && <div className="banner">{error}</div>}
      {help && <p className="muted settings-help">{help}</p>}
      {strategyId === "local" && (
        <p className="model-field-hint">
          {withStrong(t("admin.strategies.localHint", { strong: SPLIT }), t("admin.strategies.localHintStrong"))}
        </p>
      )}

      {!draft ? (
        <p className="muted">{t("common.loading")}</p>
      ) : (
        <div className="router-selects">
          <label className="model-field">
            <span>{isAutomatic ? t("admin.strategies.defaultModel") : t("admin.strategies.col.model")}</span>
            <select value={draft.model} onChange={(e) => set("model", e.target.value)}>
              {isAutomatic && <option value="">{t("admin.strategies.noneOpt")}</option>}
              {modelOptions(row?.model ?? null, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              {isAutomatic
                ? t("admin.strategies.defaultHint")
                : t("admin.strategies.fixedHint")}
            </p>
          </label>
          <label className="model-field">
            <span>{t("admin.strategies.col.fallback")}</span>
            <select value={draft.fallback} onChange={(e) => set("fallback", e.target.value)}>
              <option value="">{t("admin.strategies.noneOpt")}</option>
              {modelOptions(row?.fallback ?? null, enabledModels).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <p className="model-field-hint">
              {t("admin.strategies.fallbackHint")}
            </p>
          </label>
          {isAutomatic && (
            <>
              <label className="model-field">
                <span>{t("admin.strategies.complexModel")}</span>
                <select
                  value={draft.complex_model}
                  disabled={!draft.complex_enabled}
                  onChange={(e) => set("complex_model", e.target.value)}
                >
                  <option value="">{t("admin.strategies.noneOpt")}</option>
                  {modelOptions(row?.complex_model ?? null, enabledModels).map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="model-field">
                <span>{t("admin.strategies.complexTasks")}</span>
                <label className="model-flags" style={{ margin: 0 }}>
                  <input
                    type="checkbox"
                    checked={draft.complex_enabled}
                    onChange={(e) => set("complex_enabled", e.target.checked)}
                  />
                  {t("admin.strategies.routeComplex")}
                </label>
                <p className="model-field-hint">
                  {t("admin.strategies.complexHint")}
                </p>
              </div>
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}
