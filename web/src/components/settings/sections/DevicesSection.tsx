// Seção "Dispositivos": satélites pareados do usuário (nome, última conexão, revogar).
//
// Auto-contida: busca ao montar e atualiza a cada 5 s (o estado "conectado" é vivo).

import { useCallback, useEffect, useState } from "react";

import { errorMessage, fmtDate, useT } from "../../../i18n";
import { Button } from "../../Button";
import { ConfirmDialog, Dialog, toast } from "../../ui";
import {
  createChromePairCode,
  fetchChromeDevices,
  fetchSatelliteDevices,
  revokeChromeDevice,
  revokeSatelliteDevice,
  type ChromeDevice,
  type SatelliteDevice,
} from "../satelliteApi";

function fmtWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : fmtDate(d, { dateStyle: "short", timeStyle: "short" });
}

function fmtLeft(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Diálogo "Conectar extensão do Chrome": gera o código de uso único e mostra a contagem. */
function PairDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useT();
  const [pair, setPair] = useState<{ code: string; expires_at: string } | null>(null);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now());

  const generate = useCallback(async () => {
    setPair(null);
    setError("");
    try {
      setPair(await createChromePairCode());
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    if (open) void generate();
  }, [open, generate]);
  useEffect(() => {
    if (!open) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [open]);

  const left = pair ? Date.parse(pair.expires_at) - now : 0;
  const expired = pair !== null && left <= 0;

  async function copy() {
    if (!pair) return;
    try {
      await navigator.clipboard.writeText(pair.code);
      toast(t("settings.ext.copied"), "success");
    } catch {
      /* sem clipboard: o código está na tela */
    }
  }

  return (
    <Dialog
      open={open}
      title={t("settings.ext.dialogTitle")}
      onClose={onClose}
      actions={
        <>
          <Button variant="secondary" onClick={() => void generate()}>
            {t("settings.ext.another")}
          </Button>
          <Button variant="primary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      <ol className="settings-help">
        <li>{t("settings.ext.step1")}</li>
        <li>{t("settings.ext.step2")}</li>
      </ol>
      {error && <div className="banner">{error}</div>}
      <div className="ext-pair-code" aria-live="polite" data-expired={expired || undefined}>
        {pair ? pair.code : t("settings.ext.generating")}
      </div>
      {pair && (
        <p className="muted settings-help">
          {expired ? t("settings.ext.expired") : t("settings.ext.expires", { time: fmtLeft(left) })}
        </p>
      )}
      <div className="ext-pair-actions">
        <Button variant="secondary" size="compact" disabled={!pair || expired} onClick={() => void copy()}>
          {t("settings.ext.copy")}
        </Button>
        <a className="ext-pair-link" href="/downloads/chrome">
          {t("settings.ext.download")}
        </a>
      </div>
    </Dialog>
  );
}

export function DevicesSection() {
  const { t } = useT();
  const [devices, setDevices] = useState<SatelliteDevice[] | null>(null);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<SatelliteDevice | null>(null);
  const [chrome, setChrome] = useState<ChromeDevice[] | null>(null);
  const [chromeTarget, setChromeTarget] = useState<ChromeDevice | null>(null);
  const [pairOpen, setPairOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const [sat, ext] = await Promise.all([fetchSatelliteDevices(), fetchChromeDevices()]);
      setDevices(sat);
      setChrome(ext);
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

  async function revokeChrome() {
    if (!chromeTarget) return;
    try {
      await revokeChromeDevice(chromeTarget.device_id);
      toast(t("settings.devices.revoked"), "success");
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setChromeTarget(null);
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
      <section className="settings-section">
        <h3>{t("settings.ext.title")}</h3>
        <p className="muted settings-help">{t("settings.ext.help")}</p>
        <div className="set-row">
          <div className="set-row-text" />
          <Button variant="primary" size="compact" onClick={() => setPairOpen(true)}>
            {t("settings.ext.connect")}
          </Button>
        </div>
        {chrome && chrome.length === 0 && <p className="muted settings-help">{t("settings.ext.empty")}</p>}
        {chrome?.map((d) => (
          <div key={d.device_id} className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">{d.name}</span>
              <span className="set-row-help">
                {t("settings.ext.lastUsed", { when: fmtWhen(d.last_seen ?? d.created_at) })}
              </span>
            </div>
            <Button variant="destructive" size="compact" onClick={() => setChromeTarget(d)}>
              {t("settings.devices.revoke")}
            </Button>
          </div>
        ))}
      </section>
      <PairDialog open={pairOpen} onClose={() => { setPairOpen(false); void load(); }} />
      <ConfirmDialog
        open={chromeTarget !== null}
        title={t("settings.devices.revokeTitle")}
        message={t("settings.ext.revokeMsg", { name: chromeTarget?.name ?? "" })}
        confirmLabel={t("settings.devices.revoke")}
        destructive
        onConfirm={() => void revokeChrome()}
        onClose={() => setChromeTarget(null)}
      />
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
