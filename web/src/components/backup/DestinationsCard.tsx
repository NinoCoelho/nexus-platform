// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Destinations: list, add/edit, test, delete. */
import { useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";
import { SettingsCard } from "../admin/settingsKit";
import { CopyBlock, Field } from "./common";
import { DestinationFields } from "./DestinationFields";
import { destForm, destPayload, destReady, type DestForm } from "./model";
import type { Destination } from "./types";

const ID = /^[A-Za-z0-9_-]{1,40}$/;

export function DestinationsCard({ destinations, onChanged }: { destinations: Destination[]; onChanged: () => void }) {
  const { t } = useT();
  const [editing, setEditing] = useState<{ stored?: Destination; id: string; form: DestForm } | null>(null);
  const [deleting, setDeleting] = useState<Destination | null>(null);
  const [publicKey, setPublicKey] = useState("");
  const [testing, setTesting] = useState("");
  const [error, setError] = useState("");
  const [formError, setFormError] = useState("");

  const where = (d: Destination) =>
    d.type === "local" ? d.path
      : d.type === "s3" ? [d.endpoint, d.bucket, d.prefix].filter(Boolean).join(" / ")
        : `${d.user}@${d.host}:${d.port ?? 22} ${d.path ?? ""}`;
  const taken = editing && !editing.stored && destinations.some((d) => d.id === editing.id);

  async function save() {
    if (!editing) return;
    setFormError("");
    try {
      const out = await api<Destination>(
        "PUT",
        `/admin/backup/destinations/${editing.id}`,
        destPayload(editing.form, editing.stored?.retention),
      );
      const ownKey = Boolean(editing.form.private_key.trim());
      setEditing(null);
      toast(t("backup.dest.saved"), "success");
      // a generated key has to be authorized on the SFTP server
      if (out.type === "sftp" && !ownKey && out.public_key && out.public_key !== editing.stored?.public_key) {
        setPublicKey(out.public_key);
      }
      onChanged();
    } catch (e) {
      setFormError(errorMessage(e));
    }
  }

  async function test(id: string) {
    setTesting(id);
    setError("");
    try {
      await api("POST", `/admin/backup/destinations/${id}/test`);
      toast(t("backup.dest.testOk"), "success");
    } catch (e) {
      setError(`${id}: ${errorMessage(e)}`);
    } finally {
      setTesting("");
    }
  }

  async function remove(id: string) {
    try {
      await api("DELETE", `/admin/backup/destinations/${id}`);
      onChanged();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const open = (d?: Destination) => {
    setFormError("");
    setEditing({ stored: d, id: d?.id ?? "", form: destForm(d) });
  };

  return (
    <SettingsCard title={t("backup.dest.title")} help={t("backup.dest.help")}>
      <div className="wide bk-stack">
        {destinations.length === 0 ? (
          <p className="bk-note">{t("backup.dest.empty")}</p>
        ) : (
          <table>
            <tbody>
              {destinations.map((d) => (
                <tr key={d.id}>
                  <td><strong>{d.id}</strong></td>
                  <td className="muted">{d.type}</td>
                  <td className="bk-break">{where(d)}</td>
                  <td className="admin-actions-cell">
                    {d.type === "sftp" && d.public_key && (
                      <Button size="compact" variant="ghost" onClick={() => setPublicKey(d.public_key!)}>{t("backup.dest.showKey")}</Button>
                    )}
                    <Button size="compact" variant="ghost" loading={testing === d.id} onClick={() => void test(d.id)}>{t("backup.dest.test")}</Button>
                    <Button size="compact" variant="ghost" onClick={() => open(d)}>{t("backup.edit")}</Button>
                    <Button size="compact" variant="ghost" onClick={() => setDeleting(d)}>{t("backup.delete")}</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div><Button size="compact" variant="primary" onClick={() => open()}>{t("backup.dest.add")}</Button></div>
        {error && <p className="error">{error}</p>}
      </div>

      <Dialog
        open={editing !== null}
        title={editing?.stored ? t("backup.dest.editTitle") : t("backup.dest.add")}
        onClose={() => setEditing(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setEditing(null)}>{t("common.cancel")}</Button>
            <Button variant="primary" disabled={!editing || !ID.test(editing.id) || Boolean(taken) || !destReady(editing.form)} onClick={() => void save()}>
              {t("common.save")}
            </Button>
          </>
        }
      >
        {editing && (
          <div className="bk-stack">
            <Field label={t("backup.dest.name")} hint={taken ? t("backup.dest.nameTaken") : t("backup.dest.nameHint")}>
              <input className="input" maxLength={40} value={editing.id} readOnly={Boolean(editing.stored)} onChange={(e) => setEditing({ ...editing, id: e.target.value })} />
            </Field>
            <DestinationFields base="/admin/backup" stored={editing.stored} value={editing.form} onChange={(form) => setEditing({ ...editing, form })} />
            {formError && <p className="error">{formError}</p>}
          </div>
        )}
      </Dialog>

      <Dialog
        open={publicKey !== ""}
        title={t("backup.dest.sshKey")}
        onClose={() => setPublicKey("")}
        actions={<Button variant="primary" onClick={() => setPublicKey("")}>{t("common.close")}</Button>}
      >
        <p className="bk-note">{t("backup.dest.publicKey")}</p>
        <CopyBlock text={publicKey} />
      </Dialog>

      <ConfirmDialog
        open={deleting !== null}
        destructive
        title={t("backup.dest.deleteTitle")}
        message={t("backup.dest.deleteMsg", { name: deleting?.id ?? "" })}
        confirmLabel={t("backup.delete")}
        onConfirm={() => deleting && void remove(deleting.id)}
        onClose={() => setDeleting(null)}
      />
    </SettingsCard>
  );
}
