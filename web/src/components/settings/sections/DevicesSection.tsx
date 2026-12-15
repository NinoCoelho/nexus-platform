// Seção "Dispositivos": satélites pareados do usuário (nome, última conexão, revogar).
//
// Auto-contida: busca ao montar e atualiza a cada 5 s (o estado "conectado" é vivo).

import { useCallback, useEffect, useState } from "react";

import { Button } from "../../Button";
import { ConfirmDialog, toast } from "../../ui";
import { fetchSatelliteDevices, revokeSatelliteDevice, type SatelliteDevice } from "../satelliteApi";

function fmtWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

export function DevicesSection() {
  const [devices, setDevices] = useState<SatelliteDevice[] | null>(null);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<SatelliteDevice | null>(null);

  const load = useCallback(async () => {
    try {
      setDevices(await fetchSatelliteDevices());
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(() => void load(), 5000);
    return () => clearInterval(t);
  }, [load]);

  async function revoke() {
    if (!target) return;
    try {
      await revokeSatelliteDevice(target.device_id);
      toast("Dispositivo revogado", "success");
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setTarget(null);
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>Dispositivos</h3>
        <p className="muted settings-help">
          Computadores com o Nexus Satellite pareado a esta conta. É por eles que o agente roda
          terminal, arquivos e navegador na sua máquina. Revogar derruba a conexão e exige novo pareamento.
        </p>
        {devices && devices.length === 0 && (
          <p className="muted settings-help">
            Nenhum dispositivo pareado. Use &quot;Conectar meu computador&quot; no chat.
          </p>
        )}
        {devices?.map((d) => (
          <div key={d.device_id} className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">{d.name}</span>
              <span className="set-row-help">
                {d.connected ? "Conectado agora" : `Desconectado · última conexão ${fmtWhen(d.last_seen)}`}
              </span>
            </div>
            <Button variant="destructive" size="compact" onClick={() => setTarget(d)}>
              Revogar
            </Button>
          </div>
        ))}
      </section>
      <ConfirmDialog
        open={target !== null}
        title="Revogar dispositivo?"
        message={`O satélite "${target?.name ?? ""}" será desconectado e não poderá reconectar sem novo pareamento.`}
        confirmLabel="Revogar"
        destructive
        onConfirm={() => void revoke()}
        onClose={() => setTarget(null)}
      />
    </>
  );
}
