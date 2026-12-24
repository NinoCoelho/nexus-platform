// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Connect iPhone": confirms the password and shows a QR with address + code embedded.
// The person never sees or types a URL or code — just points the app camera.

import { useEffect, useState } from "react";

import { useT } from "../../i18n";
import { Button } from "../Button";
import { EntraReauth } from "./EntraReauth";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { createMobilePairQr } from "./satelliteApi";
import { fmtLeft, usePairing } from "./usePairing";

type Qr = { qr: string; expires_at: string };

/** Draws the QR as SVG (library loaded only when the dialog opens). */
function QrImage({ value, alt }: { value: string; alt: string }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let alive = true;
    void import("qrcode").then(async (m) => {
      const out = await m.toString(value, {
        type: "svg",
        margin: 2,
        errorCorrectionLevel: "M",
        color: { dark: "#1c1a17", light: "#ffffff" },
      });
      if (alive) setSvg(out);
    });
    return () => {
      alive = false;
    };
  }, [value]);
  return <div className="qr-box" role="img" aria-label={alt} dangerouslySetInnerHTML={{ __html: svg }} />;
}

export function MobilePairDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useT();
  const p = usePairing<Qr>(open, createMobilePairQr);

  return (
    <Dialog
      open={open}
      title={t("settings.ios.dialogTitle")}
      onClose={onClose}
      wide
      actions={
        <>
          {p.stage === "code" && (
            <Button variant="secondary" onClick={p.another}>
              {t("settings.ios.another")}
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
          <p className="settings-help">{t("settings.ios.reauthHelp")}</p>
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
            {t("settings.ios.reauthSubmit")}
          </Button>
        </form>
      ) : (
        <div className="qr-stage">
          <ol className="ext-steps">
            <li>{t("settings.ios.s1")}</li>
            <li>{t("settings.ios.s2")}</li>
            <li>{t("settings.ios.s3")}</li>
          </ol>
          {p.error && <div className="banner">{p.error}</div>}
          <div className="qr-frame" data-expired={p.expired || undefined} aria-live="polite">
            {p.pair ? (
              <QrImage value={p.pair.qr} alt={t("settings.ios.qrAlt")} />
            ) : (
              <span className="muted">{p.error ? "—" : t("settings.ios.generating")}</span>
            )}
          </div>
          {p.pair && (
            <p className="muted settings-help">
              {p.expired ? t("settings.ios.expired") : t("settings.ios.expires", { time: fmtLeft(p.left) })}
            </p>
          )}
        </div>
      )}
    </Dialog>
  );
}
