// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Deployment models — toolbar (search + new), clickable table and create/edit
// dialog. No inline editing: the whole row opens the dialog.
//
// The name in the table is the LOGICAL NAME; the real upstream appears next to it, muted
// ("GLM-Flash · GLM5.3-Flash"). Load/action errors become a LOCAL section
// banner (no global toast) and the empty state offers "New model".

import { useEffect, useMemo, useState } from "react";
import { Badge, EmptyState } from "../ui";
import { Button } from "../Button";
import { ModelDialog } from "./ModelDialog";
import { fmtNumber, useT } from "../../i18n";
import {
  describeModelError,
  listAdminModels,
  listAdminProviders,
  type ModelRow,
  type ProviderRow,
} from "../../apiModels";
import "../../styles/models.css";

/** US$/Mtok without trailing zeros (0 → "$0", 3 → "$3", 2.5 → "$2.5"). */
/** Janela de contexto compacta: 128000 → "128k", 1000000 → "1M". */
export function fmtCtx(n: number | null): string {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(2))}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

function fmtPrice(n: number): string {
  return `$${Number(n.toFixed(4))}`;
}

export default function ModelsSection() {
  const { t } = useT();
  const [models, setModels] = useState<ModelRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const [search, setSearch] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [stateFilter, setStateFilter] = useState<"" | "enabled" | "disabled">("");
  // null = closed; "new" = create; ModelRow = edit.
  const [capFilter, setCapFilter] = useState<"" | "vision" | "text">("");
  const [dialog, setDialog] = useState<ModelRow | "new" | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        const [rows, provs] = await Promise.all([
          listAdminModels(),
          // A failure in the provider list only drops the badge/filter — not the catalog.
          listAdminProviders().catch(() => null),
        ]);
        setModels(rows);
        if (provs) setProviders(provs);
        setError("");
      } catch (e) {
        setError(describeModelError(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const disabledProviders = useMemo(
    () => new Set(providers.filter((p) => !p.enabled).map((p) => p.id)),
    [providers],
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return models.filter((m) => {
      if (providerFilter && m.provider_id !== providerFilter) return false;
      if (stateFilter === "enabled" && !m.enabled) return false;
      if (stateFilter === "disabled" && m.enabled) return false;
      if (capFilter === "vision" && !m.vision) return false;
      if (capFilter === "text" && m.vision) return false;
      // Search by logical name and real upstream.
      return (
        !q || m.name.toLowerCase().includes(q) || m.upstream_model.toLowerCase().includes(q)
      );
    });
  }, [models, search, providerFilter, stateFilter, capFilter]);

  const clearFilters = () => {
    setSearch("");
    setProviderFilter("");
    setStateFilter("");
    setCapFilter("");
  };

  const openRow = (m: ModelRow) => setDialog(m);

  return (
    <section className="wide">
      <h2>{t("admin.models.title")}</h2>
      <p className="admin-lede">
        {t("admin.models.lede")}
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder={t("admin.models.search.placeholder")}
          aria-label={t("admin.models.search.aria")}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label={t("admin.models.filter.providerAria")}
          value={providerFilter}
          onChange={(e) => setProviderFilter(e.target.value)}
        >
          <option value="">{t("admin.models.filter.allProviders")}</option>
          {providers.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <select
          aria-label={t("admin.providers.filter.stateAria")}
          value={stateFilter}
          onChange={(e) => setStateFilter(e.target.value as typeof stateFilter)}
        >
          <option value="">{t("admin.providers.filter.allStates")}</option>
          <option value="enabled">{t("admin.providers.filter.enabled")}</option>
          <option value="disabled">{t("admin.providers.filter.disabled")}</option>
        </select>
        <select
          aria-label={t("admin.models.filter.capAria")}
          value={capFilter}
          onChange={(e) => setCapFilter(e.target.value as typeof capFilter)}
        >
          <option value="">{t("admin.models.filter.allCaps")}</option>
          <option value="vision">{t("admin.models.filter.vision")}</option>
          <option value="text">{t("admin.models.filter.textOnly")}</option>
        </select>
        <span className="models-toolbar-spacer" />
        <Button variant="primary" size="compact" onClick={() => setDialog("new")}>
          {t("admin.models.new")}
        </Button>
      </div>

      {loading ? (
        <p className="muted">{t("admin.models.loading")}</p>
      ) : filtered.length === 0 && models.length === 0 ? (
        <EmptyState
          message={t("admin.models.empty")}
          action={{ label: t("admin.models.new"), onClick: () => setDialog("new") }}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          message={
            search.trim()
              ? t("admin.providers.noResults", { q: search.trim() })
              : t("admin.models.noMatch")
          }
          action={{ label: t("admin.providers.clearFilters"), onClick: clearFilters }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("admin.models.col.model")}</th>
              <th>{t("admin.models.col.provider")}</th>
              <th className="num">{t("admin.models.col.context")}</th>
              <th className="num">{t("admin.models.col.price")}</th>
              <th>{t("admin.models.col.default")}</th>
              <th>{t("admin.providers.col.state")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((m) => (
              <tr
                key={m.name}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={t("admin.models.openAria", { name: m.name })}
                onClick={() => openRow(m)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openRow(m);
                  }
                }}
              >
                <td>
                  <strong>{m.name}</strong>
                  {m.upstream_model && (
                    <span className="muted model-cell-upstream"> · {m.upstream_model}</span>
                  )}
                  {m.reasoning_levels.length > 0 && (
                    <span
                      className="model-vision"
                      title={t("admin.models.reasoningLevels", { levels: m.reasoning_levels.join(", ") })}
                    >
                      {t("admin.models.badge.reasoning")}
                    </span>
                  )}
                  {m.deployment_effective !== "cloud" && (
                    <span className="model-vision" title={t("admin.models.deployEffective")}>
                      {m.deployment_effective === "local" ? t("admin.models.badge.local") : t("admin.models.badge.private")}
                    </span>
                  )}
                  {!m.routing_enabled && (
                    <span className="model-vision" title={t("admin.models.notAutoTitle")}>
                      {t("admin.models.badge.notAuto")}
                    </span>
                  )}
                  {m.tools_ok === false && (
                    <>
                      {" "}
                      <Badge tone="warning">{t("admin.models.badge.noTools")}</Badge>
                    </>
                  )}
                  {m.vision && (
                    <span className="model-vision" title={t("admin.models.visionTitle")}>
                      {t("admin.models.badge.vision")}
                    </span>
                  )}
                </td>
                <td className="muted">
                  {m.provider_name ?? "—"}
                  {m.provider_id && disabledProviders.has(m.provider_id) && (
                    <>
                      {" "}
                      <Badge tone="warning">{t("admin.models.providerDisabled")}</Badge>
                    </>
                  )}
                </td>
                <td
                  className="num"
                  title={
                    m.context_window
                      ? t("admin.models.ctx.tokens", { v: fmtNumber(m.context_window) })
                      : m.context_window_effective
                        ? t("admin.models.ctx.estimatedTitle", { v: fmtNumber(m.context_window_effective) })
                        : t("admin.models.ctx.unknown")
                  }
                >
                  {m.context_window
                    ? fmtCtx(m.context_window)
                    : m.context_window_effective
                      ? <span className="muted">{t("admin.models.ctx.estimated", { v: fmtCtx(m.context_window_effective) })}</span>
                      : "—"}
                </td>
                <td className="num">
                  {fmtPrice(m.input_price)} / {fmtPrice(m.output_price)}
                </td>
                <td>
                  {m.is_default || m.default_plan || m.default_execute ? (
                    <>
                      {m.is_default && <Badge tone="accent">default</Badge>}{" "}
                      {m.default_plan && <Badge tone="accent">{t("admin.models.badge.plan")}</Badge>}{" "}
                      {m.default_execute && <Badge tone="accent">{t("admin.models.badge.execute")}</Badge>}
                    </>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
                <td>
                  {m.enabled ? (
                    <Badge tone="success">{t("admin.providers.badge.enabled")}</Badge>
                  ) : (
                    <Badge tone="warning">{t("admin.providers.badge.disabled")}</Badge>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <ModelDialog
        open={dialog !== null}
        model={dialog === "new" || dialog === null ? null : dialog}
        onClose={() => setDialog(null)}
        onSaved={() => void refresh()}
      />
    </section>
  );
}
