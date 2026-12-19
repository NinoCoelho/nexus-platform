// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Offboard a DISABLED account: a reason is mandatory (it goes to the audit log).

import { useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { reasonValid } from "../handover/adminModel";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";

export default function OffboardDialog({
  user, onClose, onDone,
}: { user: { id: string; email: string } | null; onClose: () => void; onDone: () => void }) {
  const { t } = useT();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit() {
    if (!user) return;
    setBusy(true);
    setError("");
    try {
      await api("POST", `/admin/offboarding/users/${user.id}/offboard`, { reason: reason.trim() });
      toast(t("org.offboard.offboardDone"));
      setReason("");
      onDone();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={user !== null}
      title={t("org.offboard.offboardTitle", { email: user?.email ?? "" })}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="destructive" loading={busy} disabled={!reasonValid(reason)} onClick={() => void submit()}>
            {t("org.offboard.offboardConfirm")}
          </Button>
        </>
      }
    >
      <p className="settings-help">{t("org.offboard.offboardBody")}</p>
      <label className="settings-field">
        <span>{t("org.offboard.reasonLabel")}</span>
        <textarea rows={3} value={reason} maxLength={2000} placeholder={t("org.offboard.reasonPh")} onChange={(e) => setReason(e.target.value)} />
      </label>
      {error && <div className="banner" role="alert" style={{ marginTop: "var(--space-3)" }}>{error}</div>}
    </Dialog>
  );
}
