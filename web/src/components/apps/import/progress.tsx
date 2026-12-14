import { useEffect, useRef } from "react";
import { Check, Circle, Loader, X } from "lucide-react";
import { Button } from "../../Button";
import type { CsvProposal } from "../api/vault";

export interface ImportLogEntry {
  path: string;
  action: string;
  status: "pending" | "working" | "done" | "error";
  error?: string;
  size?: number;
}

const ACTION_LABELS: Record<string, string> = {
  import: "importado",
  process: "processando",
  convert: "convertendo",
  csv_app_queued: "na fila para análise",
  create_table: "criando tabela",
  migrate_data: "migrando dados",
};

export function ImportProgress({ log, stats, onCancel }: {
  log: ImportLogEntry[];
  stats: { imported: number; processed: number; errors: number } | null;
  onCancel: () => void;
}) {
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [log]);

  const done = log.filter((e) => e.status === "done").length;
  const total = log.length || 1;
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((done / total) * 100)}>
        <div style={{ width: `${Math.round((done / total) * 100)}%` }} />
      </div>
      <div className="ax-imp-muted">{stats ? "Concluído" : `${done} de ${total} arquivos`}</div>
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
            <span className="ax-imp-muted">{ACTION_LABELS[e.action] ?? ""}</span>
            {e.error && <span className="ax-imp-log-error">{e.error}</span>}
          </div>
        ))}
        <div ref={endRef} />
      </div>
      {!stats && <div><Button size="compact" onClick={onCancel}>Cancelar</Button></div>}
    </div>
  );
}

export function CsvReviewPanel({ proposal, analyzing, onApprove, onSkip }: {
  proposal: CsvProposal | null;
  analyzing: boolean;
  onApprove: () => void;
  onSkip: () => void;
}) {
  if (analyzing) {
    return (
      <div className="ax-imp-stack ax-imp-center">
        <span className="ax-imp-spinner" aria-hidden="true" />
        <div className="ax-imp-muted">Analisando estrutura dos dados CSV…</div>
      </div>
    );
  }
  if (!proposal) {
    return (
      <div className="ax-imp-stack">
        <div className="ax-imp-muted">Não foi possível analisar este arquivo CSV.</div>
        <div><Button size="compact" onClick={onSkip}>Pular</Button></div>
      </div>
    );
  }
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">Modelo de dados proposto</div>
      <div className="ax-imp-muted">Revise as entidades e relacionamentos que o agente identificou. Você pode aprovar ou pular.</div>
      <div className="ax-imp-entities">
        {proposal.entities.map((en, i) => (
          <div key={i} className="ax-imp-entity">
            <div className="ax-imp-strong">{en.name}</div>
            <div className="ax-imp-tags">
              {en.fields.map((f, j) => (
                <span key={j} className="ax-imp-tag">{f.name}<em>{f.kind}</em></span>
              ))}
            </div>
          </div>
        ))}
      </div>
      {proposal.relationships.length > 0 && (
        <div className="ax-imp-stack">
          <div className="ax-imp-strong">Relacionamentos</div>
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
        <Button variant="primary" size="compact" onClick={onApprove}>Aprovar e criar tabelas</Button>
        <Button size="compact" onClick={onSkip}>Pular</Button>
      </div>
    </div>
  );
}
