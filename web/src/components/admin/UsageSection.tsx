// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Usage per user (calls + cost, overall total) — admin pattern:
// search, clickable row opens the detail with tokens in/out. Read-only.
// Below, the "by model and strategy" block (/admin/usage/models): each
// row is model × strategy — '' = direct model choice.

import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api";
import { errorMessage, fmtCurrency, fmtNumber, useT } from "../../i18n";
import {
  listUsageByModel,
  strategyLabel,
  type ModelUsageRow,
} from "../../apiModels";
import type { UsageRow, UserRow } from "../../types";
import { Dialog, EmptyState, Skeleton } from "../ui";
import "../../styles/models.css";

export default function UsageSection({ users }: { users: UserRow[] }) {
  const { t } = useT();
  const [usage, setUsage] = useState<UsageRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<UsageRow | null>(null);

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
      } catch (e) {
        setError(errorMessage(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      usage.filter(
        (r) =>
          !term ||
          r.user_id.toLowerCase().includes(term) ||
          (emails.get(r.user_id) ?? "").toLowerCase().includes(term),
      ),
    [usage, term, emails],
  );

  return (
    <section className="wide">
      <h2>{t("org.usage.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.usage.searchPh")}
          value={search}
          aria-label={t("org.usage.searchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState message={usage.length === 0 ? t("org.usage.emptyNone") : t("org.usage.emptySearch")} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.usage.colUser")}</th>
              <th>{t("org.usage.colCalls")}</th>
              <th>{t("org.usage.colCost")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => (
              <tr
                key={row.user_id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.usage.detailAria", { user: emails.get(row.user_id) ?? row.user_id })}
                onClick={() => setDetail(row)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(row)}
              >
                <td>{emails.get(row.user_id) ?? `${row.user_id.slice(0, 8)}…`}</td>
                <td className="num">{row.calls}</td>
                <td className="num">{fmtCurrency(Number(row.cost_usd), "USD", 4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <UsageByModel />

      <Dialog
        open={detail !== null}
        title={t("org.usage.dialogTitle")}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>{t("org.usage.colUser")}</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>{t("org.usage.colCalls")}</span>
              <input readOnly className="num" value={detail.calls} />
            </label>
            <label className="settings-field">
              <span>{t("org.usage.tokensIn")}</span>
              <input readOnly className="num" value={fmtNumber(detail.input_tokens ?? 0)} />
            </label>
            <label className="settings-field">
              <span>{t("org.usage.tokensCached")}</span>
              <input readOnly className="num" value={fmtNumber(detail.cached_input_tokens ?? 0)} />
            </label>
            <label className="settings-field">
              <span>{t("org.usage.tokensOut")}</span>
              <input readOnly className="num" value={fmtNumber(detail.output_tokens ?? 0)} />
            </label>
            <label className="settings-field">
              <span>{t("org.usage.colCost")}</span>
              <input readOnly className="num" value={fmtCurrency(Number(detail.cost_usd), "USD", 4)} />
            </label>
          </div>
        )}
      </Dialog>
    </section>
  );
}

/* ---- by model and strategy ----------------------------------------------- */

/** "By model and strategy" block — GET /admin/usage/models: each row is
 * model × strategy ('' = direct choice; "automatic" = routed by the
 * heuristic). Read-only; the route may not exist on an old gateway — 404
 * becomes a local notice, the rest of the section keeps working. */
function UsageByModel() {
  const { t } = useT();
  const [rows, setRows] = useState<ModelUsageRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setRows(await listUsageByModel());
      } catch (e) {
        setError(
          e instanceof ApiError && e.status === 404
            ? t("org.usage.noModelView")
            : errorMessage(e),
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

  const term = search.trim().toLowerCase();
  const filtered = useMemo(() => {
    const list = rows.filter(
      (r) => !term || r.model.toLowerCase().includes(term) || strategyLabel(r.strategy).toLowerCase().includes(term),
    );
    // most expensive first — the natural reading of "where is the cost"
    return [...list].sort(
      (a, b) => Number(b.cost_usd) - Number(a.cost_usd) || b.calls - a.calls,
    );
  }, [rows, term]);

  return (
    <div className="usage-by-model">
      <h3>{t("org.usage.byModel")}</h3>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.usage.modelSearchPh")}
          value={search}
          aria-label={t("org.usage.modelSearchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={rows.length === 0 ? t("org.usage.modelEmptyNone") : t("org.usage.emptySearch")}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.usage.colModel")}</th>
              <th>{t("org.usage.colStrategy")}</th>
              <th>{t("org.usage.colCalls")}</th>
              <th>{t("org.usage.colTokens")}</th>
              <th title={t("org.usage.cachedHelp")}>{t("org.usage.colCached")}</th>
              <th>{t("org.usage.colCost")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((r) => (
              <tr key={`${r.model}·${r.strategy}`}>
                <td>
                  <strong>{r.model}</strong>
                </td>
                <td className="muted">
                  {r.strategy === "" ? t("org.usage.direct") : strategyLabel(r.strategy)}
                </td>
                <td className="num">{r.calls}</td>
                <td className="num">
                  {fmtNumber((r.input_tokens ?? 0) + (r.output_tokens ?? 0))}
                </td>
                <td className="num">{fmtNumber(r.cached_input_tokens)}</td>
                <td className="num">{fmtCurrency(Number(r.cost_usd), "USD", 4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
