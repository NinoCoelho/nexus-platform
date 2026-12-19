// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Dispositivos pareados (satellites/extensões) — padrão do admin: busca,
// linha clicável abre o detalhe, revogação como ícone + ConfirmDialog.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { DeviceRow, UserRow } from "../../types";
import { ConfirmDialog, Dialog, EmptyState, Skeleton } from "../ui";
import { fmtListDate } from "./UsersSection";

export default function DevicesSection({ users }: { users: UserRow[] }) {
  const { t } = useT();
  const [devices, setDevices] = useState<DeviceRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<DeviceRow | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<DeviceRow | null>(null);

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setDevices(await api<DeviceRow[]>("GET", "/admin/devices"));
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
      devices.filter(
        (d) =>
          !term ||
          (d.name ?? "").toLowerCase().includes(term) ||
          (d.kind ?? "").toLowerCase().includes(term) ||
          d.device_id.toLowerCase().includes(term) ||
          (emails.get(d.user_id) ?? "").toLowerCase().includes(term),
      ),
    [devices, term, emails],
  );

  return (
    <section className="wide">
      <h2>{t("org.devices.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.devices.searchPh")}
          value={search}
          aria-label={t("org.devices.searchAria")}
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
        <EmptyState message={devices.length === 0 ? t("org.devices.emptyNone") : t("org.devices.emptySearch")} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.common.name")}</th>
              <th>{t("org.common.type")}</th>
              <th>{t("org.common.owner")}</th>
              <th>{t("org.common.lastUse")}</th>
              <th>{t("org.common.status")}</th>
              <th aria-label={t("org.common.actions")} />
            </tr>
          </thead>
          <tbody>
            {filtered.map((d) => (
              <tr
                key={d.device_id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.devices.detailAria", { name: d.name ?? d.device_id })}
                onClick={() => setDetail(d)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(d)}
              >
                <td>
                  <strong>{d.name ?? "—"}</strong>
                </td>
                <td className="muted">{d.kind ?? "—"}</td>
                <td>{emails.get(d.user_id) ?? `${d.user_id.slice(0, 8)}…`}</td>
                <td className="muted">{d.last_seen ? fmtListDate(d.last_seen) : "—"}</td>
                <td>{d.revoked_at ? t("org.common.revoked") : t("org.common.active")}</td>
                <td className="admin-actions-cell">
                  {!d.revoked_at && (
                    <button
                      className="icon-btn danger"
                      title={t("org.devices.revokeTitle")}
                      aria-label={t("org.devices.revokeAria", { name: d.name ?? d.device_id })}
                      onClick={(e) => {
                        e.stopPropagation();
                        setRevokeTarget(d);
                      }}
                    >
                      ✕
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={detail !== null}
        title={detail ? t("org.devices.dialogTitle", { name: detail.name ?? detail.device_id }) : t("org.devices.dialogTitleBare")}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>{t("org.common.name")}</span>
              <input readOnly value={detail.name ?? "—"} />
            </label>
            <label className="settings-field">
              <span>{t("org.common.type")}</span>
              <input readOnly value={detail.kind ?? "—"} />
            </label>
            <label className="settings-field">
              <span>{t("org.common.owner")}</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>{t("org.common.status")}</span>
              <input readOnly value={detail.revoked_at ? t("org.common.revoked") : t("org.common.active")} />
            </label>
            <label className="settings-field">
              <span>{t("org.common.lastUse")}</span>
              <input readOnly value={detail.last_seen ?? "—"} />
            </label>
            <label className="settings-field">
              <span>{t("org.devices.deviceId")}</span>
              <input readOnly value={detail.device_id} />
            </label>
          </div>
        )}
      </Dialog>

      <ConfirmDialog
        open={revokeTarget !== null}
        destructive
        title={t("org.devices.revokeTitle")}
        message={
          revokeTarget
            ? t("org.devices.revokeMsg", { name: revokeTarget.name ?? revokeTarget.device_id })
            : ""
        }
        confirmLabel={t("org.common.revoke")}
        onConfirm={() => {
          if (revokeTarget) void api("DELETE", `/admin/devices/${revokeTarget.device_id}`).then(() => refresh());
        }}
        onClose={() => setRevokeTarget(null)}
      />
    </section>
  );
}
