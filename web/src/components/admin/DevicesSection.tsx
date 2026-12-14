// Dispositivos pareados (satellites/extensões) — padrão do admin: busca,
// linha clicável abre o detalhe, revogação como ícone + ConfirmDialog.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { DeviceRow, UserRow } from "../../types";
import { ConfirmDialog, Dialog, EmptyState, Skeleton } from "../ui";
import { dateBr } from "./UsersSection";

export default function DevicesSection({ users }: { users: UserRow[] }) {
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
        setError(String(e));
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
      <h2>Dispositivos</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por nome, tipo ou dono…"
          value={search}
          aria-label="Buscar dispositivos"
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
        <EmptyState message={devices.length === 0 ? "nenhum device pareado" : "nenhum device para a busca"} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Nome</th>
              <th>Tipo</th>
              <th>Dono</th>
              <th>Último uso</th>
              <th>Status</th>
              <th aria-label="Ações" />
            </tr>
          </thead>
          <tbody>
            {filtered.map((d) => (
              <tr
                key={d.device_id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes do dispositivo ${d.name ?? d.device_id}`}
                onClick={() => setDetail(d)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(d)}
              >
                <td>
                  <strong>{d.name ?? "—"}</strong>
                </td>
                <td className="muted">{d.kind ?? "—"}</td>
                <td>{emails.get(d.user_id) ?? `${d.user_id.slice(0, 8)}…`}</td>
                <td className="muted">{d.last_seen ? dateBr(d.last_seen) : "—"}</td>
                <td>{d.revoked_at ? "revogado" : "ativo"}</td>
                <td className="admin-actions-cell">
                  {!d.revoked_at && (
                    <button
                      className="icon-btn danger"
                      title="Revogar device"
                      aria-label={`Revogar dispositivo ${d.name ?? d.device_id}`}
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
        title={detail ? `Device — ${detail.name ?? detail.device_id}` : "Device"}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>Nome</span>
              <input readOnly value={detail.name ?? "—"} />
            </label>
            <label className="settings-field">
              <span>Tipo</span>
              <input readOnly value={detail.kind ?? "—"} />
            </label>
            <label className="settings-field">
              <span>Dono</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>Status</span>
              <input readOnly value={detail.revoked_at ? "revogado" : "ativo"} />
            </label>
            <label className="settings-field">
              <span>Último uso</span>
              <input readOnly value={detail.last_seen ?? "—"} />
            </label>
            <label className="settings-field">
              <span>Device id</span>
              <input readOnly value={detail.device_id} />
            </label>
          </div>
        )}
      </Dialog>

      <ConfirmDialog
        open={revokeTarget !== null}
        destructive
        title="Revogar device"
        message={
          revokeTarget
            ? `Revogar o token do device “${revokeTarget.name ?? revokeTarget.device_id}”? O satellite precisa parear de novo.`
            : ""
        }
        confirmLabel="Revogar"
        onConfirm={() => {
          if (revokeTarget) void api("DELETE", `/admin/devices/${revokeTarget.device_id}`).then(() => refresh());
        }}
        onClose={() => setRevokeTarget(null)}
      />
    </section>
  );
}
