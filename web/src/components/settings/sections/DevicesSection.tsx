// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Devices" section: the user's paired satellites (name, last connection, revoke).
//
// Self-contained: fetches on mount and refreshes every 5 s (the "connected" state is live).

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../api";
import { errorMessage, fmtDate, useT } from "../../../i18n";
import { Input } from "../../Input";
import { Button } from "../../Button";
import { EntraReauth } from "../EntraReauth";
import { ConfirmDialog, Dialog, toast } from "../../ui";
import { MobilePairDialog } from "../MobilePairDialog";
import { SatellitePairDialog } from "../SatellitePairDialog";
import { SatelliteDeviceRow } from "./SatelliteDeviceRow";
import { fmtLeft, usePairing } from "../usePairing";
import {
  createChromePairCode,
  fetchMobileDevices,
  revokeMobileDevice,
  type MobileDevice,
  fetchChromeDevices,
  fetchChromePackage,
  versionLess,
  type ChromePackage,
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

async function copyText(text: string, okMsg: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMsg, "success");
  } catch {
    /* no clipboard: the text is on screen */
  }
}

/** "Connect Chrome extension" dialog: generates the one-time code and shows the countdown. */
function PairDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useT();
  const { email, password, setPassword, busy, error, pair, left, expired, stage, confirmPassword, another, entra, waiting, confirmEntra } =
    usePairing<{ code: string; expires_at: string }>(open, createChromePairCode);

  return (
    <Dialog
      open={open}
      title={t("settings.ext.dialogTitle")}
      onClose={onClose}
      wide
      actions={
        <>
          {stage === "code" && (
            <Button variant="secondary" onClick={another}>
              {t("settings.ext.another")}
            </Button>
          )}
          <Button variant="secondary" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      {stage === "password" ? (
        <form className="ext-reauth" onSubmit={(e) => void confirmPassword(e)}>
          <p className="settings-help">{t("settings.ext.reauthHelp")}</p>
          <EntraReauth label={entra} waiting={waiting} onClick={confirmEntra} />
          <Input label={t("settings.ext.reauthEmail")} value={email} readOnly autoComplete="username" />
          <Input
            label={t("settings.ext.reauthPassword")}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            autoFocus={entra === null}
          />
          {error && <div className="banner">{error}</div>}
          <Button variant={entra === null ? "primary" : "secondary"} type="submit" disabled={!password || busy}>
            {t("settings.ext.reauthSubmit")}
          </Button>
        </form>
      ) : (
        <>
          <h4 className="ext-steps-title">{t("settings.ext.stepsTitle")}</h4>
          <ol className="ext-steps">
            <li>
              {t("settings.ext.s1")}{" "}
              <a className="ext-pair-link" href="/downloads/chrome">{t("settings.ext.download")}</a>
            </li>
            <li>
              {t("settings.ext.s2")}
              <div className="ext-steps-copy">
                <code>chrome://extensions</code>
                <Button variant="secondary" size="compact" onClick={() => void copyText("chrome://extensions", t("settings.ext.copiedUrl"))}>
                  {t("settings.ext.copyUrl")}
                </Button>
              </div>
              <span className="set-row-help">{t("settings.ext.urlNote")}</span>
            </li>
            <li>{t("settings.ext.s3")}</li>
            <li>{t("settings.ext.s4")}</li>
            <li>
              {t("settings.ext.s5")}
              <div className="ext-steps-copy">
                <code>{window.location.origin}</code>
                <Button variant="secondary" size="compact" onClick={() => void copyText(window.location.origin, t("settings.ext.copiedUrl"))}>
                  {t("settings.ext.copyAddress")}
                </Button>
              </div>
            </li>
          </ol>
          {error && <div className="banner">{error}</div>}
          <div className="ext-pair-code" aria-live="polite" data-expired={expired || undefined}>
            {pair ? pair.code : error ? "—" : t("settings.ext.generating")}
          </div>
          {pair && (
            <p className="muted settings-help">
              {expired ? t("settings.ext.expired") : t("settings.ext.expires", { time: fmtLeft(left) })}
            </p>
          )}
          <div className="ext-pair-actions">
            <Button variant="secondary" size="compact" disabled={!pair || expired} onClick={() => pair && void copyText(pair.code, t("settings.ext.copied"))}>
              {t("settings.ext.copy")}
            </Button>
          </div>
        </>
      )}
    </Dialog>
  );
}

export function DevicesSection() {
  const { t } = useT();
  const [devices, setDevices] = useState<SatelliteDevice[] | null>(null);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<SatelliteDevice | null>(null);
  const [chrome, setChrome] = useState<ChromeDevice[] | null>(null);
  const [pkg, setPkg] = useState<ChromePackage | null>(null);
  const [chromeTarget, setChromeTarget] = useState<ChromeDevice | null>(null);
  const [pairOpen, setPairOpen] = useState(false);
  const [phones, setPhones] = useState<MobileDevice[] | null>(null);
  const [phoneTarget, setPhoneTarget] = useState<MobileDevice | null>(null);
  const [phonePairOpen, setPhonePairOpen] = useState(false);
  const [eligible, setEligible] = useState(false);
  const [satPairOpen, setSatPairOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      setDevices(await fetchSatelliteDevices());
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  // The extension list is independent: if it fails, the satellites keep showing.
  const loadChrome = useCallback(async () => {
    try {
      setChrome(await fetchChromeDevices());
    } catch {
      setChrome([]);
    }
  }, []);

  const loadPhones = useCallback(async () => {
    try {
      setPhones(await fetchMobileDevices());
    } catch {
      setPhones([]);
    }
  }, []);

  useEffect(() => {
    void load();
    void loadChrome();
    void loadPhones();
    void fetchChromePackage().then(setPkg);
    const timer = setInterval(() => { void load(); void loadChrome(); void loadPhones(); }, 5000);
    return () => clearInterval(timer);
  }, [load, loadChrome, loadPhones]);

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

  async function revokePhone() {
    if (!phoneTarget) return;
    try {
      await revokeMobileDevice(phoneTarget.device_id);
      toast(t("settings.devices.revoked"), "success");
      await loadPhones();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setPhoneTarget(null);
    }
  }

  async function revokeChrome() {
    if (!chromeTarget) return;
    try {
      await revokeChromeDevice(chromeTarget.device_id);
      toast(t("settings.devices.revoked"), "success");
      await loadChrome();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setChromeTarget(null);
    }
  }

  useEffect(() => {
    api<{ eligible: boolean }>("GET", "/api/satellite/onboarding")
      .then((o) => setEligible(!!o.eligible))
      .catch(() => setEligible(false));
  }, []);

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <SatellitePairDialog open={satPairOpen} onClose={() => setSatPairOpen(false)} onConnected={() => void load()} />
      <section className="settings-section">
        <h3>{t("settings.devices.title")}</h3>
        <p className="muted settings-help">
          {t("settings.devices.help")}
        </p>
        {eligible && (
          <div className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">
                {t(devices && devices.length > 0 ? "settings.devices.addTitle" : "settings.devices.connectTitle")}
              </span>
              <span className="set-row-help">{t("settings.devices.connectHelp")}</span>
            </div>
            <Button variant="primary" size="compact" onClick={() => setSatPairOpen(true)}>
              {t(devices && devices.length > 0 ? "settings.devices.add" : "settings.devices.connect")}
            </Button>
          </div>
        )}
        {devices && devices.length === 0 && (
          <p className="muted settings-help">
            {t("settings.devices.empty")}
          </p>
        )}
        {devices?.map((d) => (
          <SatelliteDeviceRow key={d.device_id} device={d} onRevoke={() => setTarget(d)} onChanged={() => void load()} />
        ))}
      </section>
      <section className="settings-section">
        <h3>{t("settings.ext.title")}</h3>
        <p className="muted settings-help">{t("settings.ext.help")}</p>
        {pkg && (
          <div className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">{t("settings.ext.pkgTitle", { version: pkg.version })}</span>
              <span className="set-row-help">{t("settings.ext.pkgHelp")}</span>
            </div>
            <a className="btn btn-secondary compact" href="/downloads/chrome" download>
              {t("settings.ext.download")}
            </a>
          </div>
        )}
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
                {d.client_version ? ` · v${d.client_version}` : ""}
                {pkg && d.client_version && versionLess(d.client_version, pkg.version)
                  ? ` · ${t("settings.ext.outdated", { version: pkg.version })}`
                  : ""}
              </span>
            </div>
            <Button variant="destructive" size="compact" onClick={() => setChromeTarget(d)}>
              {t("settings.devices.revoke")}
            </Button>
          </div>
        ))}
      </section>
      <section className="settings-section">
        <h3>{t("settings.ios.title")}</h3>
        <p className="muted settings-help">{t("settings.ios.help")}</p>
        <div className="set-row">
          <div className="set-row-text" />
          <Button variant="primary" size="compact" onClick={() => setPhonePairOpen(true)}>
            {t("settings.ios.connect")}
          </Button>
        </div>
        {phones && phones.length === 0 && <p className="muted settings-help">{t("settings.ios.empty")}</p>}
        {phones?.map((d) => (
          <div key={d.device_id} className="set-row">
            <div className="set-row-text">
              <span className="set-row-label">{d.name}</span>
              <span className="set-row-help">
                {t("settings.ext.lastUsed", { when: fmtWhen(d.last_seen ?? d.created_at) })}
                {d.client_version ? ` · v${d.client_version}` : ""}
              </span>
            </div>
            <Button variant="destructive" size="compact" onClick={() => setPhoneTarget(d)}>
              {t("settings.devices.revoke")}
            </Button>
          </div>
        ))}
      </section>
      <MobilePairDialog open={phonePairOpen} onClose={() => { setPhonePairOpen(false); void loadPhones(); }} />
      <ConfirmDialog
        open={phoneTarget !== null}
        title={t("settings.devices.revokeTitle")}
        message={t("settings.ext.revokeMsg", { name: phoneTarget?.name ?? "" })}
        confirmLabel={t("settings.devices.revoke")}
        destructive
        onConfirm={() => void revokePhone()}
        onClose={() => setPhoneTarget(null)}
      />
      <PairDialog open={pairOpen} onClose={() => { setPairOpen(false); void loadChrome(); }} />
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
