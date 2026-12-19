// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef } from "react";
import { Check, Circle, Loader, X } from "lucide-react";
import { Button } from "../../Button";
import type { CsvProposal } from "../api/vault";
import { useT } from "../../../i18n";
import { fieldKindLabel } from "../types/labels";

export interface ImportLogEntry {
  path: string;
  action: string;
  status: "pending" | "working" | "done" | "error";
  error?: string;
  size?: number;
}

export function ImportProgress({ log, stats, onCancel }: {
  log: ImportLogEntry[];
  stats: { imported: number; processed: number; errors: number } | null;
  onCancel: () => void;
}) {
  const { t } = useT();
  const actionLabels: Record<string, string> = {
    import: t("apps.import.act.import"),
    process: t("apps.import.act.process"),
    convert: t("apps.import.act.convert"),
    csv_app_queued: t("apps.import.act.queued"),
    create_table: t("apps.import.act.createTable"),
    migrate_data: t("apps.import.act.migrate"),
  };
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [log]);

  const done = log.filter((e) => e.status === "done").length;
  const total = log.length || 1;
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((done / total) * 100)}>
        <div style={{ width: `${Math.round((done / total) * 100)}%` }} />
      </div>
      <div className="ax-imp-muted">{stats ? t("apps.import.progressDone") : t("apps.import.progressOf", { done, total })}</div>
      <div className="ax-imp-log">
        {log.map((e, i) => (
          <div key={i} className={`ax-imp-log-row ${e.status}`}>
            <span className="ax-imp-log-icon">
              {e.status === "done" && <Check size={13} />}
              {e.status === "working" && <Loader size={13} />}
              {e.status === "error" && <X size={13} />}
              {e.status === "pending" && <Circle size={11} />}
            </span>
            <span className="ax-imp-log-path">{e.path}</span>
            <span className="ax-imp-muted">{actionLabels[e.action] ?? ""}</span>
            {e.error && <span className="ax-imp-log-error">{e.error}</span>}
          </div>
        ))}
        <div ref={endRef} />
      </div>
      {!stats && <div><Button size="compact" onClick={onCancel}>{t("common.cancel")}</Button></div>}
    </div>
  );
}

export function CsvReviewPanel({ proposal, analyzing, onApprove, onSkip }: {
  proposal: CsvProposal | null;
  analyzing: boolean;
  onApprove: () => void;
  onSkip: () => void;
}) {
  const { t } = useT();
  if (analyzing) {
    return (
      <div className="ax-imp-stack ax-imp-center">
        <span className="ax-imp-spinner" aria-hidden="true" />
        <div className="ax-imp-muted">{t("apps.import.analyzing")}</div>
      </div>
    );
  }
  if (!proposal) {
    return (
      <div className="ax-imp-stack">
        <div className="ax-imp-muted">{t("apps.import.analyzeFailed")}</div>
        <div><Button size="compact" onClick={onSkip}>{t("apps.import.skip")}</Button></div>
      </div>
    );
  }
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">{t("apps.import.proposedModel")}</div>
      <div className="ax-imp-muted">{t("apps.import.reviewHint")}</div>
      <div className="ax-imp-entities">
        {proposal.entities.map((en, i) => (
          <div key={i} className="ax-imp-entity">
            <div className="ax-imp-strong">{en.name}</div>
            <div className="ax-imp-tags">
              {en.fields.map((f, j) => (
                <span key={j} className="ax-imp-tag">{f.name}<em>{fieldKindLabel(f.kind, t)}</em></span>
              ))}
            </div>
          </div>
        ))}
      </div>
      {proposal.relationships.length > 0 && (
        <div className="ax-imp-stack">
          <div className="ax-imp-strong">{t("apps.import.relationships")}</div>
          {proposal.relationships.map((r, i) => (
            <div key={i} className="ax-imp-rel">
              <span>{r.from}</span>
              <em>{r.type}</em>
              <span>{r.to}</span>
              {r.description && <span className="ax-imp-muted">{r.description}</span>}
            </div>
          ))}
        </div>
      )}
      <div className="ax-imp-actions">
        <Button variant="primary" size="compact" onClick={onApprove}>{t("apps.import.approveCreate")}</Button>
        <Button size="compact" onClick={onSkip}>{t("apps.import.skip")}</Button>
      </div>
    </div>
  );
}
