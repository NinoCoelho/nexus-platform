// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Retention rules of one destination, with a preview of what they would delete. */
import { useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtBytes, fmtDateTime, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import { Field } from "./common";
import { destForm, destPayload, POLICY_KEYS, policyFromForm, policyToForm } from "./model";
import type { Destination, History, RetentionPreview } from "./types";

export function RetentionDialog({ destination, history, onSaved, onClose }: {
  destination: Destination; history: History | null; onSaved: () => void; onClose: () => void;
}) {
  const { t } = useT();
  const [form, setForm] = useState(() => policyToForm(destination.retention));
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const simulate = () =>
    run(async () => {
      setPreview(await api<RetentionPreview>("POST", `/admin/backup/destinations/${destination.id}/retention-preview`, policyFromForm(form)));
    });
  const save = () =>
    run(async () => {
      await api("PUT", `/admin/backup/destinations/${destination.id}`, destPayload(destForm(destination), policyFromForm(form)));
      toast(t("backup.retention.saved"), "success");
      onSaved();
      onClose();
    });

  return (
    <Dialog
      open
      wide
      title={t("backup.retention.title", { name: destination.id })}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button loading={busy} onClick={() => void simulate()}>{t("backup.retention.preview")}</Button>
          {/* saving only after seeing the effect of exactly these values */}
          <Button variant="primary" disabled={!preview || busy} onClick={() => void save()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="bk-stack">
        <p className="bk-note">{t("backup.retention.help")}</p>
        <div className="admin-card-grid">
          {POLICY_KEYS.map((key) => (
            <Field key={key} label={t(`backup.retention.${key}` as I18nKey)}>
              <input
                className="input"
                type="number"
                min={0}
                step={key === "max_gb" ? "any" : 1}
                placeholder={key === "min_copies" ? "2" : ""}
                value={form[key]}
                onChange={(e) => {
                  setForm({ ...form, [key]: e.target.value });
                  setPreview(null);
                }}
              />
            </Field>
          ))}
        </div>
        {history && <UsageLine history={history} />}
        {preview && (
          <div className={`bk-box ${preview.over_budget || preview.delete.length ? "bk-warn" : ""}`}>
            <strong>{preview.delete.length ? t("backup.retention.willDelete", { n: preview.delete.length }) : t("backup.retention.nothing")}</strong>
            <span className="bk-note">{t("backup.retention.after", { size: fmtBytes(preview.used_bytes) })}</span>
            {preview.over_budget && <span className="error">{t("backup.retention.overBudget")}</span>}
            {preview.delete.length > 0 && (
              <ul>
                {preview.delete.map((d) => (
                  <li key={d.backup_id}>{fmtDateTime(d.created_at)} · {t(`backup.reason.${d.reason}` as I18nKey)}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </div>
    </Dialog>
  );
}

/** Volume in use against the limit, and the expected size of the next backup. */
export function UsageLine({ history }: { history: History }) {
  const { t } = useT();
  return (
    <span className="bk-note">
      {history.max_bytes
        ? t("backup.retention.usedOf", { used: fmtBytes(history.used_bytes), max: fmtBytes(history.max_bytes) })
        : t("backup.retention.used", { used: fmtBytes(history.used_bytes) })}
      {history.estimated_next_bytes !== null && ` · ${t("backup.retention.next", { size: fmtBytes(history.estimated_next_bytes) })}`}
    </span>
  );
}
