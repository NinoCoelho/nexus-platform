// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Who got in, who left, who asked and who decided. Managers only; the log is append-only.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { useT, type I18nKey } from "../../i18n";
import { auditKey, type AuditEntry } from "./model";
import { When, type Guard } from "./parts";

export default function FolderHistory({ folderId, guard, version }: {
  folderId: string; guard: Guard;
  /** Changes whenever the member list was edited. */
  version: unknown;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  useEffect(() => {
    if (!open) return;
    void guard(async () => setRows(await api<AuditEntry[]>("GET", `/api/shared-folders/${folderId}/audit`)));
  }, [open, folderId, guard, version]);

  return (
    <details className="co-history" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{t("collab.history.title")}</summary>
      {rows === null ? <p className="co-hint">{t("common.loading")}</p> : (
        <ul className="co-feed">
          {rows.map((r) => (
            <li key={r.id} className="co-feed-row">
              <div className="co-grow">
                <p className="co-feed-title">
                  {t(`collab.history.${auditKey(r.action)}` as I18nKey, {
                    actor: r.actor || "—",
                    subject: r.subject_type === "*" ? t("collab.picker.everyone") : r.subject || "—",
                    role: r.role ? t(`collab.role.${r.role}` as I18nKey) : "",
                  })}
                </p>
                <p className="co-sub"><When iso={r.ts} /></p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
