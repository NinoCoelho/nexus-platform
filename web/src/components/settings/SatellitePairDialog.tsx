// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Connect this computer": confirms the password and generates a single-use invite (10 min).
// The button opens the app with the link; the permanent token never appears (the app exchanges the code for it).

import { useCallback, useEffect, useState } from "react";

import { useT } from "../../i18n";
import { Button } from "../Button";
import { EntraReauth } from "./EntraReauth";
import { toast } from "../ui";
import { Input } from "../Input";
import { Dialog } from "../ui";
import {
  createSatellitePairCode,
  fetchSatelliteDevices,
  fetchSatelliteDownload,
  fetchSatelliteInviteStatus,
  type SatelliteInvite,
  fmtMb,
  type SatelliteDevice,
  type SatelliteDownload,
} from "./satelliteApi";
import { fmtLeft, usePairing } from "./usePairing";
import {
  detectOs,
  hasInstallScript as hasScript,
  linuxBinaries,
  linuxOneLiner,
  macInstaller,
  type DeviceOs,
} from "./satelliteInstallModel";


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
  const p = usePairing<SatelliteInvite>(open, create);
  const [dl, setDl] = useState<SatelliteDownload | null>(null);
  /** device that consumed THIS invite (null = invite still active/expired) */
  const [consumedBy, setConsumedBy] = useState<{ id: string; alias: string } | null>(null);
  const [showCode, setShowCode] = useState(false);
  const [os, setOs] = useState<DeviceOs>(() => detectOs(typeof navigator === "undefined" ? "" : navigator.userAgent));
  const files = dl?.files ?? [];
  const hasInstallScript = hasScript(files);
  const mac = macInstaller(files);

  useEffect(() => {
    if (!open) {
      setConsumedBy(null);
      setShowCode(false);
      setAlias("");
      setTags("");
      setMakeDefault(false);
      return;
    }
    fetchSatelliteDevices().then(setExisting).catch(() => setExisting([]));
    fetchSatelliteDownload().then(setDl).catch(() => { /* sem instalador: segue sem o link */ });
  }, [open]);

  // With the invite open, tracks THIS invite (not the general connected state):
  // reconnection of another machine does not close the dialog — only the NEW device that
  // consumed the code. Fallback: old gateway without the invites route.
  const waiting = p.pair !== null && !p.expired && consumedBy === null;
  useEffect(() => {
    if (!waiting || !p.pair?.invite_id) return;
    const iv = setInterval(() => {
      void fetchSatelliteInviteStatus(p.pair!.invite_id)
        .then((st) => {
          if (st.status === "consumed") {
            setConsumedBy({ id: st.device_id ?? "", alias: st.device_alias ?? "" });
            onConnected?.();
          }
        })
        .catch(() => {
          /* route missing (old gateway): stays open until it expires */
        });
    }, 2500);
    return () => clearInterval(iv);
  }, [waiting, p.pair, onConnected]);

  return (
    <Dialog
      open={open}
      title={t(existing.length > 0 ? "settings.sat.addDialogTitle" : "settings.sat.dialogTitle")}
      onClose={onClose}
      wide
      actions={
        <>
          {p.stage === "code" && !consumedBy && (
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
          <EntraReauth label={p.entra} waiting={p.waiting} onClick={p.confirmEntra} />
          <Input label={t("settings.ext.reauthEmail")} value={p.email} readOnly autoComplete="username" />
          <Input
            label={t("settings.ext.reauthPassword")}
            type="password"
            value={p.password}
            onChange={(e) => p.setPassword(e.target.value)}
            autoComplete="current-password"
            autoFocus={p.entra === null}
          />
          {p.error && <div className="banner">{p.error}</div>}
          <Button variant={p.entra === null ? "primary" : "secondary"} type="submit" disabled={!p.password || p.busy}>
            {t("settings.sat.reauthSubmit")}
          </Button>
        </form>
      ) : consumedBy ? (
        <p className="settings-help">
          {consumedBy.alias
            ? t("settings.sat.consumedBy", { name: consumedBy.alias })
            : t("settings.sat.connected")}
        </p>
      ) : (
        <div className="qr-stage">
          <div role="tablist" aria-label={t("settings.sat.os.label")} style={{ display: "flex", gap: 8, marginBottom: 8 }}>
            {(["macos", "linux", "windows"] as DeviceOs[]).map((o) => (
              <button
                key={o}
                type="button"
                role="tab"
                aria-selected={os === o}
                className={`btn compact ${os === o ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setOs(o)}
              >
                {t(`settings.sat.os.${o}`)}
              </button>
            ))}
          </div>
          {os === "macos" && (
            <>
              <ol className="ext-steps">
                <li>
                  {t("settings.sat.os.mac.s1")}{" "}
                  {mac ? (
                    <a href={mac.url} download title={mac.filename}>
                      {t("settings.sat.os.mac.download", { version: dl?.version ?? "", size: fmtMb(mac.size) })}
                    </a>
                  ) : (
                    <span className="muted">{dl ? t("settings.sat.os.mac.none") : ""}</span>
                  )}
                </li>
                <li>{t("settings.sat.os.mac.s2")}</li>
                <li>{t("settings.sat.os.mac.s3")}</li>
              </ol>
            </>
          )}
          {os === "linux" && (
            <ol className="ext-steps">
              <li>{t("settings.sat.os.linux.s1")}</li>
              <li>{t("settings.sat.os.linux.s2")}</li>
              <li>{t("settings.sat.os.linux.s3")}</li>
            </ol>
          )}
          {os === "windows" && (
            <div className="set-row">
              <div className="set-row-text">
                <span className="set-row-label">{t("settings.sat.os.win.title")}</span>
                <span className="set-row-help">{t("settings.sat.os.win.help")}</span>
              </div>
            </div>
          )}
          {p.error && <div className="banner">{p.error}</div>}
          {p.pair && os !== "windows" ? (
            <>
              {/* Mac: deep link is the primary path */}
              {os === "macos" && (<>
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
              </>)}

              {os === "linux" && (<>
              {/* Server (Linux): code and one-liner */}
              <div className="set-row" style={{ marginTop: 12 }}>
                <div className="set-row-text">
                  <code
                    className="pair-code"
                    style={{
                      display: "inline-block",
                      marginTop: 6,
                      padding: "4px 10px",
                      borderRadius: 6,
                      fontSize: 16,
                      letterSpacing: 1,
                      cursor: "pointer",
                    }}
                    title={t("settings.sat.copyCode")}
                    onClick={() => {
                      void navigator.clipboard
                        .writeText(p.pair!.code)
                        .then(() => {
                          toast(t("settings.sat.copiedCode"), "success");
                        })
                        .catch(() => {});
                    }}
                  >
                    {p.pair.code}
                  </code>
                  {" "}
                  <button
                    type="button"
                    className="btn btn-secondary compact"
                    onClick={() => {
                      void navigator.clipboard
                        .writeText(p.pair!.code)
                        .then(() => {
                          toast(t("settings.sat.copiedCode"), "success");
                        })
                        .catch(() => {});
                    }}
                  >
                    {t("settings.sat.copyCode")}
                  </button>
                </div>
              </div>
              {hasInstallScript ? (
                <div className="set-row" style={{ marginTop: 8 }}>
                  <div className="set-row-text">
                    <span className="set-row-label">{t("settings.sat.oneLinerTitle")}</span>
                    <span className="set-row-help">{t("settings.sat.oneLinerHelp")}</span>
                    <div style={{ display: "flex", gap: 8, marginTop: 6, alignItems: "center" }}>
                      <code
                        style={{
                          flex: 1,
                          padding: "6px 10px",
                          borderRadius: 6,
                          fontSize: 12,
                          wordBreak: "break-all",
                          background: "var(--bg-muted, #eee)",
                        }}
                      >
                        {linuxOneLiner(p.pair.server, p.pair.code)}
                      </code>
                      <button
                        type="button"
                        className="btn btn-secondary compact"
                        onClick={() => {
                          void navigator.clipboard
                            .writeText(linuxOneLiner(p.pair!.server, p.pair!.code))
                            .then(() => {
                              toast(t("settings.sat.copiedCmd"), "success");
                            })
                            .catch(() => {});
                        }}
                      >
                        {t("settings.sat.copyCmd")}
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <p className="muted settings-help">{dl ? t("settings.sat.os.linux.noScript") : ""}</p>
              )}
              {linuxBinaries(files).length > 0 && (
                <p className="muted settings-help">
                  {t("settings.sat.os.linux.manual")}{" "}
                  {linuxBinaries(files).map((f) => (
                    <a key={f.filename} href={f.url} download title={f.filename} style={{ marginRight: 8 }}>
                      {f.filename.includes("aarch64") ? "aarch64" : f.filename.includes("x86_64") ? "x86_64" : f.filename}
                    </a>
                  ))}
                </p>
              )}
              </>)}

              <p className="muted settings-help">
                {p.expired
                  ? t("settings.sat.expired")
                  : t("settings.sat.waitingAdd", { time: fmtLeft(p.left) })}
              </p>
            </>
          ) : p.pair ? null : (
            <span className="muted">{p.error ? "—" : t("settings.sat.generating")}</span>
          )}
        </div>
      )}
    </Dialog>
  );
}
