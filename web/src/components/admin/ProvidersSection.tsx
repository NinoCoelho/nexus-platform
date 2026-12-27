// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Deployment providers — toolbar (search + new), clickable table and
// create/edit dialog. Same pattern as the other admin lists:
// no inline edit, LOCAL error banner, empty state with action.
//
// The "Key" column shows has_key (the key itself NEVER comes back from the server —
// it stays encrypted there). Deleting a provider with linked models fails
// 409 provider_in_use — explained in the dialog.

import { useEffect, useMemo, useState } from "react";
import { Badge, EmptyState } from "../ui";
import { Button } from "../Button";
import { ProviderDialog } from "./ProviderDialog";
import { useT } from "../../i18n";
import { describeModelError, listAdminProviders, type ProviderRow } from "../../apiModels";
import "../../styles/models.css";

export default function ProvidersSection() {
  const { t } = useT();
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState<"" | "enabled" | "disabled">("");
  const [keyFilter, setKeyFilter] = useState<"" | "with" | "without">("");
  // null = closed; "new" = create; ProviderRow = edit.
  const [dialog, setDialog] = useState<ProviderRow | "new" | null>(null);

  const refresh = useMemo(
    () => async () => {
      try {
        setProviders(await listAdminProviders());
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

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return providers.filter((p) => {
      if (stateFilter === "enabled" && !p.enabled) return false;
      if (stateFilter === "disabled" && p.enabled) return false;
      if (keyFilter === "with" && !p.has_key) return false;
      if (keyFilter === "without" && p.has_key) return false;
      return !q || p.name.toLowerCase().includes(q) || p.base_url.toLowerCase().includes(q);
    });
  }, [providers, search, stateFilter, keyFilter]);

  const clearFilters = () => {
    setSearch("");
    setStateFilter("");
    setKeyFilter("");
  };

  const openRow = (p: ProviderRow) => setDialog(p);

  return (
    <section className="wide">
      <h2>{t("admin.providers.title")}</h2>
      <p className="admin-lede">
        {t("admin.providers.lede")}
      </p>

      {error && <div className="banner">{error}</div>}

      <div className="models-toolbar">
        <input
          type="search"
          placeholder={t("admin.providers.search.placeholder")}
          aria-label={t("admin.providers.search.aria")}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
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
          aria-label={t("admin.providers.filter.keyAria")}
          value={keyFilter}
          onChange={(e) => setKeyFilter(e.target.value as typeof keyFilter)}
        >
          <option value="">{t("admin.providers.filter.anyKey")}</option>
          <option value="with">{t("admin.providers.filter.withKey")}</option>
          <option value="without">{t("admin.providers.filter.withoutKey")}</option>
        </select>
        <span className="models-toolbar-spacer" />
        <Button variant="primary" size="compact" onClick={() => setDialog("new")}>
          {t("admin.providers.new")}
        </Button>
      </div>

      {loading ? (
        <p className="muted">{t("admin.providers.loading")}</p>
      ) : filtered.length === 0 && providers.length === 0 ? (
        <EmptyState
          message={t("admin.providers.empty")}
          action={{ label: t("admin.providers.new"), onClick: () => setDialog("new") }}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          message={
            search.trim()
              ? t("admin.providers.noResults", { q: search.trim() })
              : t("admin.providers.noMatch")
          }
          action={{ label: t("admin.providers.clearFilters"), onClick: clearFilters }}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("admin.providers.col.name")}</th>
              <th>Base URL</th>
              <th>{t("admin.providers.col.local")}</th>
              <th>{t("admin.providers.col.key")}</th>
              <th>{t("admin.providers.col.state")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((p) => (
              <tr
                key={p.id}
                className="row-link"
                tabIndex={0}
                role="button"
                aria-label={t("admin.providers.openAria", { name: p.name })}
                onClick={() => openRow(p)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openRow(p);
                  }
                }}
              >
                <td>
                  <strong>{p.name}</strong>
                </td>
                <td className="muted">{p.kind === "claude_code" ? t("admin.claudeCode.where") : p.base_url}</td>
                <td>
                  {p.local ? <Badge tone="accent">{t("admin.providers.badge.local")}</Badge> : <span className="muted">—</span>}
                </td>
                <td>
                  {p.kind === "claude_code" ? <span className="muted">—</span> : p.has_key ? <Badge tone="success">{t("admin.providers.badge.keySet")}</Badge> : <span className="muted">{t("admin.providers.badge.noKey")}</span>}
                </td>
                <td>
                  {p.enabled ? (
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

      <ProviderDialog
        open={dialog !== null}
        provider={dialog === "new" || dialog === null ? null : dialog}
        onClose={() => setDialog(null)}
        onSaved={() => void refresh()}
      />
    </section>
  );
}
