// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Linha de um satélite em Configurações → Dispositivos: identidade (alias/tags/padrão)
// editável. O rascunho vive aqui, não na lista, para o polling de 5 s não apagar a edição.

import { useState } from "react";

import { errorMessage, fmtDate, useT } from "../../../i18n";
import { Button } from "../../Button";
import { Input } from "../../Input";
import { toast } from "../../ui";
import { type SatelliteDevice, updateSatelliteDevice } from "../satelliteApi";

function fmtWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : fmtDate(d, { dateStyle: "short", timeStyle: "short" });
}

export function SatelliteDeviceRow({
  device: d,
  onRevoke,
  onChanged,
}: {
  device: SatelliteDevice;
  onRevoke: () => void;
  onChanged: () => void;
}) {
  const { t } = useT();
  const [editing, setEditing] = useState(false);
  const [alias, setAlias] = useState(d.alias);
  const [tags, setTags] = useState(d.tags.join(", "));
  const [isDefault, setIsDefault] = useState(d.default);
  const [error, setError] = useState("");

  function open() {
    setAlias(d.alias);
    setTags(d.tags.join(", "));
    setIsDefault(d.default);
    setError("");
    setEditing(true);
  }

  async function save() {
    try {
      await updateSatelliteDevice(d.device_id, {
        alias,
        tags: tags.split(",").map((x) => x.trim()).filter(Boolean),
        default: isDefault,
      });
      toast(t("settings.devices.saved"), "success");
      setEditing(false);
      onChanged();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const left = d.refresh_expires_at ? Date.parse(d.refresh_expires_at) - Date.now() : null;
  const reauth =
    left === null || Number.isNaN(left) || left > 14 * 86_400_000
      ? null
      : left <= 0
        ? t("settings.devices.reauthExpired")
        : t("settings.devices.reauthBy", { when: fmtWhen(d.refresh_expires_at as string) });
  const meta = [
    d.os,
    d.hostname,
    t(`settings.devices.profile.${d.profile ?? "interactive"}`),
    reauth,
  ].filter(Boolean).join(" · ");
  return (
    <div className="set-row" style={editing ? { flexWrap: "wrap" } : undefined}>
      <div className="set-row-text">
        <span className="set-row-label">
          {d.alias}
          {d.default ? ` · ${t("settings.devices.default")}` : ""}
        </span>
        <span className="set-row-help">
          {d.connected ? t("settings.devices.connected") : t("settings.devices.disconnected", { when: fmtWhen(d.last_seen) })}
          {meta ? ` · ${meta}` : ""}
          {d.tags.length ? ` · ${d.tags.map((x) => `#${x}`).join(" ")}` : ""}
        </span>
      </div>
      {!editing && (
        <>
          <Button variant="secondary" size="compact" onClick={open}>{t("settings.devices.edit")}</Button>
          <Button variant="destructive" size="compact" onClick={onRevoke}>{t("settings.devices.revoke")}</Button>
        </>
      )}
      {editing && (
        <div style={{ flexBasis: "100%", display: "grid", gap: 8 }}>
          <Input label={t("settings.devices.alias")} help={t("settings.devices.aliasHelp")} value={alias} onChange={(e) => setAlias(e.target.value)} error={error || undefined} />
          <Input label={t("settings.devices.tags")} help={t("settings.devices.tagsHelp")} value={tags} onChange={(e) => setTags(e.target.value)} />
          <label className="set-row-help">
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} /> {t("settings.devices.makeDefault")}
          </label>
          <div style={{ display: "flex", gap: 8 }}>
            <Button variant="primary" size="compact" onClick={() => void save()}>{t("settings.devices.save")}</Button>
            <Button variant="secondary" size="compact" onClick={() => setEditing(false)}>{t("settings.devices.cancel")}</Button>
          </div>
        </div>
      )}
    </div>
  );
}
