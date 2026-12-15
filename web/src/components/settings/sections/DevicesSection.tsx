// Seção "Dispositivos": satélites pareados do usuário (nome, última conexão, revogar).
//
// Auto-contida: busca ao montar e atualiza a cada 5 s (o estado "conectado" é vivo).

import { useCallback, useEffect, useState } from "react";

import { errorMessage, fmtDate, useT } from "../../../i18n";
import { Button } from "../../Button";
import { ConfirmDialog, toast } from "../../ui";
import { fetchSatelliteDevices, revokeSatelliteDevice, type SatelliteDevice } from "../satelliteApi";

function fmtWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : fmtDate(d, { dateStyle: "short", timeStyle: "short" });
}

export function DevicesSection() {
  const { t } = useT();
  const [devices, setDevices] = useState<SatelliteDevice[] | null>(null);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<SatelliteDevice | null>(null);

  const load = useCallback(async () => {
    try {
      setDevices(await fetchSatelliteDevices());
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load]);

  async function revoke() {
    if (!target) return;
    try {
      await revokeSatelliteDevice(target.device_id);
      toast(t("settings.devices.revoked"), "success");
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setTarget(null);
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>{t("settings.devices.title")}</h3>
        <p className="muted settings-help">
          {t("settings.devices.help")}
        </p>
        {devices && devices.length === 0 && (
          <p className="muted settings-help">
            {t("settings.devices.empty")}
          </p>
        )}
        {devices?.map((d) => (
          <div key={d.device_id} className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">{d.name}</span>
              <span className="set-row-help">
                {d.connected ? t("settings.devices.connected") : t("settings.devices.disconnected", { when: fmtWhen(d.last_seen) })}
              </span>
            </div>
            <Button variant="destructive" size="compact" onClick={() => setTarget(d)}>
              {t("settings.devices.revoke")}
            </Button>
          </div>
        ))}
      </section>
      <ConfirmDialog
        open={target !== null}
        title={t("settings.devices.revokeTitle")}
        message={t("settings.devices.revokeMsg", { name: target?.name ?? "" })}
        confirmLabel={t("settings.devices.revoke")}
        destructive
        onConfirm={() => void revoke()}
        onClose={() => setTarget(null)}
      />
    </>
  );
}
