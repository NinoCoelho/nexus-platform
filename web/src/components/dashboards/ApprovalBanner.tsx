// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { TriangleAlert } from "lucide-react";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { dashboards } from "./api";
import type { PendingApproval } from "./approval";

/** Aviso de alteração aguardando aprovação humana + diálogo que explica o que será exposto. */
export default function ApprovalBanner({ id, pending, onApproved }: { id: string; pending: PendingApproval; onApproved: () => void }) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const mode = pending.requestedMode;
  const modeKey = mode === "public" || mode === "restricted" || mode === "private" ? mode : null;
  const reason = pending.reason || t("dashboards.approval.noReason");

  const approve = async () => {
    setBusy(true);
    setErr("");
    try {
      await dashboards.approve(id);
      setOpen(false);
      toast(t("dashboards.approval.done"), "success");
      onApproved();
    } catch (e) {
      setErr(t("dashboards.approval.failed", { msg: (e as Error).message }));
    } finally { setBusy(false); }
  };

  return (
    <>
      <div className="de-approval" role="alert">
        <TriangleAlert size={16} aria-hidden />
        <span className="de-approval-text">{t("dashboards.approval.banner", { reason })}</span>
        <Button size="compact" variant="primary" onClick={() => { setErr(""); setOpen(true); }}>{t("dashboards.approval.review")}</Button>
      </div>
      <Dialog
        open={open} title={t("dashboards.approval.title")} onClose={() => !busy && setOpen(false)}
        actions={<>
          <Button variant="secondary" disabled={busy} onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={busy} onClick={() => void approve()}>{t("dashboards.approval.confirm")}</Button>
        </>}
      >
        <div className="de-approve-body">
          <p>{t("dashboards.approval.reason", { reason })}</p>
          <p>
            {modeKey
              ? t("dashboards.approval.mode", { mode: t(`dashboards.access.${modeKey}` as never), help: t(`dashboards.access.${modeKey}.help` as never) })
              : t("dashboards.approval.generic")}
          </p>
          {(pending.changedWidgets.length > 0 || pending.changedFiles.length > 0) && (
            <ul className="de-approval-list">
              {pending.changedWidgets.length > 0 && <li>{t("dashboards.approval.widgets", { list: pending.changedWidgets.join(", ") })}</li>}
              {pending.changedFiles.length > 0 && <li>{t("dashboards.approval.files", { list: pending.changedFiles.join(", ") })}</li>}
            </ul>
          )}
          <p>{t("dashboards.approval.keep")}</p>
          {err && <p className="de-err" role="alert">{err}</p>}
        </div>
      </Dialog>
    </>
  );
}
