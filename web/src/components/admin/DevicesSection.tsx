import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type DeviceRow = {
  device_id: string;
  user_id: string;
  name: string;
  kind: string;
  last_seen: string | null;
  revoked_at: string | null;
};

/** Dispositivos pareados (satellites/extensões) — revogar token via /admin/devices. */
export default function DevicesSection() {
  const [devices, setDevices] = useState<DeviceRow[]>([]);

  const refresh = useMemo(() => async () => {
    setDevices(await api<DeviceRow[]>("GET", "/admin/devices"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <section className="wide">
      <h2>Dispositivos</h2>
      <table>
        <tbody>
          {devices.map((d) => (
            <tr key={d.device_id}>
              <td><strong>{d.name}</strong> <span className="muted">({d.kind})</span></td>
              <td>{d.user_id.slice(0, 8)}…</td>
              <td className="muted">{d.device_id}</td>
              <td>{d.last_seen ?? "—"}</td>
              <td>{d.revoked_at ? "revogado" : "ativo"}</td>
              <td>
                {!d.revoked_at && (
                  <button onClick={async () => {
                    await api("DELETE", `/admin/devices/${d.device_id}`);
                    void refresh();
                  }}>Revogar</button>
                )}
              </td>
            </tr>
          ))}
          {devices.length === 0 && (
            <tr><td className="muted">nenhum device pareado</td><td /><td /><td /><td /><td /></tr>
          )}
        </tbody>
      </table>
    </section>
  );
}
