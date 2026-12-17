// "Conectar este computador": confirma a senha e gera um convite de uso único (10 min).
// O botão abre o app com o link; o token permanente nunca aparece (o app troca o código por ele).

import { useCallback, useEffect, useState } from "react";

import { api } from "../../api";
import { useT } from "../../i18n";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import {
  createSatellitePairCode,
  fetchSatelliteDevices,
  fetchSatelliteDownload,
  fmtMb,
  type SatelliteDevice,
  type SatelliteDownload,
} from "./satelliteApi";
import { fmtLeft, usePairing } from "./usePairing";

type Invite = { deep_link: string; code: string; server: string; expires_at: string };

export function SatellitePairDialog({
  open,
  onClose,
  onConnected,
}: {
  open: boolean;
  onClose: () => void;
  onConnected?: () => void;
}) {
  const { t } = useT();
  // identidade escolhida ANTES de gerar o convite: o servidor a aplica quando o app parear
  const [alias, setAlias] = useState("");
  const [tags, setTags] = useState("");
  const [makeDefault, setMakeDefault] = useState(false);
  const [existing, setExisting] = useState<SatelliteDevice[]>([]);
  const create = useCallback(
    (ticket: string) =>
      createSatellitePairCode(ticket, {
        alias: alias.trim() || undefined,
        tags: tags.split(",").map((x) => x.trim()).filter(Boolean),
        make_default: makeDefault,
      }),
    [alias, tags, makeDefault],
  );
  const p = usePairing<Invite>(open, create);
  const [dl, setDl] = useState<SatelliteDownload | null>(null);
  const [connected, setConnected] = useState(false);
  const [showCode, setShowCode] = useState(false);

  useEffect(() => {
    if (!open) {
      setConnected(false);
      setShowCode(false);
      setAlias("");
      setTags("");
      setMakeDefault(false);
      return;
    }
    fetchSatelliteDevices().then(setExisting).catch(() => setExisting([]));
    fetchSatelliteDownload().then(setDl).catch(() => { /* sem instalador: segue sem o link */ });
  }, [open]);

  // Com o convite aberto, acompanha a conexão e avisa quando o app entrar.
  const waiting = p.pair !== null && !p.expired && !connected;
  useEffect(() => {
    if (!waiting) return;
    const iv = setInterval(() => {
      void api<{ connected: boolean }>("GET", "/api/satellite/onboarding")
        .then((o) => {
          if (o.connected) {
            setConnected(true);
            onConnected?.();
          }
        })
        .catch(() => {});
    }, 2500);
    return () => clearInterval(iv);
  }, [waiting, onConnected]);

  return (
    <Dialog
      open={open}
      title={t("settings.sat.dialogTitle")}
      onClose={onClose}
      wide
      actions={
        <>
          {p.stage === "code" && !connected && (
            <Button variant="secondary" onClick={p.another}>
              {t("settings.sat.another")}
            </Button>
          )}
          <Button variant="secondary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      {p.stage === "password" ? (
        <form className="ext-reauth" onSubmit={(e) => void p.confirmPassword(e)}>
          <p className="settings-help">{t("settings.sat.reauthHelp")}</p>
          <p className="settings-help">{t("settings.sat.identityHelp")}</p>
          {existing.length > 0 && (
            <p className="muted settings-help">
              {t("settings.sat.existing", { list: existing.map((d) => d.alias).join(", ") })}
            </p>
          )}
          <Input label={t("settings.devices.alias")} help={t("settings.devices.aliasHelp")} value={alias} onChange={(e) => setAlias(e.target.value)} />
          <Input label={t("settings.devices.tags")} help={t("settings.devices.tagsHelp")} value={tags} onChange={(e) => setTags(e.target.value)} />
          {existing.length > 0 && (
            <label className="set-row-help">
              <input type="checkbox" checked={makeDefault} onChange={(e) => setMakeDefault(e.target.checked)} /> {t("settings.devices.makeDefault")}
            </label>
          )}
          <Input label={t("settings.ext.reauthEmail")} value={p.email} readOnly autoComplete="username" />
          <Input
            label={t("settings.ext.reauthPassword")}
            type="password"
            value={p.password}
            onChange={(e) => p.setPassword(e.target.value)}
            autoComplete="current-password"
            autoFocus
          />
          {p.error && <div className="banner">{p.error}</div>}
          <Button variant="primary" type="submit" disabled={!p.password || p.busy}>
            {t("settings.sat.reauthSubmit")}
          </Button>
        </form>
      ) : connected ? (
        <p className="settings-help">{t("settings.sat.connected")}</p>
      ) : (
        <div className="qr-stage">
          <ol className="ext-steps">
            <li>
              {t("settings.sat.s1")}
              {dl?.available &&
                dl.files.map((f) => (
                  <>
                    {" "}
                    <a key={f.filename} href={f.url} download title={f.filename}>
                      {t("settings.sat.download", { target: f.platform === "macos" ? "macOS" : f.filename, size: fmtMb(f.size) })}
                    </a>
                  </>
                ))}
            </li>
            <li>{t("settings.sat.s2")}</li>
            <li>{t("settings.sat.s3")}</li>
          </ol>
          {p.error && <div className="banner">{p.error}</div>}
          {p.pair ? (
            <>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <a className="btn btn-primary" href={p.pair.deep_link} aria-disabled={p.expired}>
                  {t("settings.sat.openApp")}
                </a>
                <button type="button" className="link-btn" onClick={() => setShowCode((v) => !v)}>
                  {t("settings.sat.manual")}
                </button>
              </div>
              {showCode && (
                <p className="muted settings-help">
                  {t("settings.sat.manualHelp", { server: p.pair.server, code: p.pair.code })}
                </p>
              )}
              <p className="muted settings-help">
                {p.expired ? t("settings.sat.expired") : t("settings.sat.waiting", { time: fmtLeft(p.left) })}
              </p>
            </>
          ) : (
            <span className="muted">{p.error ? "—" : t("settings.sat.generating")}</span>
          )}
        </div>
      )}
    </Dialog>
  );
}
