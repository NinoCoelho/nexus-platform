// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Fields of a destination, shared by the Admin form and the new-installation restore. */
import { useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Check, CopyBlock, Field } from "./common";
import { targetChanged, type DestForm } from "./model";
import type { Destination, DestType } from "./types";

export function DestinationFields({ value, onChange, base, stored, setup = false }: {
  value: DestForm;
  onChange: (v: DestForm) => void;
  /** "/admin/backup" or "/auth/restore" */
  base: string;
  stored?: Destination;
  setup?: boolean;
}) {
  const { t } = useT();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<DestForm>) => onChange({ ...value, ...patch });
  // another host has another key: it must be fetched and confirmed again
  const setHost = (patch: Partial<DestForm>) => set({ ...patch, host_key: "", fingerprint: "", confirmed: false });
  const text = (key: keyof DestForm, label: string, opts: { hint?: string; placeholder?: string; type?: string } = {}) => (
    <Field label={label} hint={opts.hint}>
      <input
        className="input"
        type={opts.type ?? "text"}
        autoComplete={opts.type === "password" ? "new-password" : "off"}
        placeholder={opts.placeholder}
        value={String(value[key])}
        onChange={(e) => set({ [key]: e.target.value })}
      />
    </Field>
  );
  const keptSecret = stored && !targetChanged(value, stored);

  async function run(work: () => Promise<void>) {
    setError("");
    setBusy(true);
    try {
      await work();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const fetchHostKey = () =>
    run(async () => {
      const out = await api<{ host_key: string; fingerprint: string }>("POST", `${base}/host-key`, {
        host: value.host.trim(),
        port: Number(value.port) || 22,
      });
      set({ ...out, confirmed: false });
    });
  const generateKey = () =>
    run(async () => set(await api<{ private_key: string; public_key: string }>("POST", `${base}/ssh-key`)));

  return (
    <div className="bk-stack">
      <Field label={t("backup.dest.type")}>
        <select className="input" value={value.type} disabled={Boolean(stored)} onChange={(e) => set({ type: e.target.value as DestType })}>
          <option value="local">{t("backup.dest.local")}</option>
          <option value="s3">S3</option>
          <option value="sftp">SFTP</option>
        </select>
      </Field>
      {value.type === "local" && text("path", t("backup.dest.path"), { placeholder: "/var/backups/nexus" })}
      {value.type === "s3" && (
        <>
          {text("endpoint", t("backup.dest.endpoint"), { hint: t("backup.dest.endpointHint"), placeholder: "https://…" })}
          {text("region", t("backup.dest.region"))}
          {text("bucket", "Bucket")}
          {text("prefix", t("backup.dest.prefix"))}
          {text("access_key", "Access key")}
          {text("secret_key", "Secret key", {
            type: "password",
            hint: stored?.has_secret_key ? (keptSecret ? t("backup.dest.secretKept") : t("backup.dest.secretAgain")) : undefined,
          })}
        </>
      )}
      {value.type === "sftp" && (
        <>
          <Field label={t("backup.dest.host")}>
            <input className="input" value={value.host} onChange={(e) => setHost({ host: e.target.value })} />
          </Field>
          <Field label={t("backup.dest.port")}>
            <input className="input" type="number" min={1} max={65535} value={value.port} onChange={(e) => setHost({ port: e.target.value })} />
          </Field>
          {text("user", t("backup.dest.user"))}
          {text("path", t("backup.dest.folder"), { placeholder: "nexus-backups" })}

          <div className="bk-box">
            <strong>{t("backup.dest.hostKey")}</strong>
            {value.confirmed && !value.fingerprint ? (
              <span className="bk-note">{t("backup.dest.hostKeyStored")}</span>
            ) : value.fingerprint ? (
              <>
                <pre>{value.fingerprint}</pre>
                <Check checked={value.confirmed} onChange={(v) => set({ confirmed: v })}>{t("backup.dest.confirmHost")}</Check>
              </>
            ) : (
              <span className="bk-note">{t("backup.dest.hostKeyHelp")}</span>
            )}
            <div>
              <Button size="compact" type="button" loading={busy} disabled={!value.host.trim()} onClick={() => void fetchHostKey()}>
                {t("backup.dest.fetchHostKey")}
              </Button>
            </div>
          </div>

          <div className="bk-box">
            <strong>{t("backup.dest.sshKey")}</strong>
            <span className="bk-note">{setup ? t("backup.dest.sshKeySetup") : t("backup.dest.sshKeyHelp")}</span>
            {setup && (
              <div>
                <Button size="compact" type="button" onClick={() => void generateKey()}>{t("backup.dest.generateKey")}</Button>
              </div>
            )}
            {value.public_key && (
              <>
                <span className="bk-note">{t("backup.dest.publicKey")}</span>
                <CopyBlock text={value.public_key} />
              </>
            )}
            <details>
              <summary>{t("backup.dest.ownKey")}</summary>
              <textarea
                className="input bk-mono"
                rows={4}
                spellCheck={false}
                placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
                value={value.public_key ? "" : value.private_key}
                onChange={(e) => set({ private_key: e.target.value, public_key: "" })}
              />
            </details>
          </div>
        </>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
