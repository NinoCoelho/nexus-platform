// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useT } from "../../../i18n";
import { Badge, EmptyState } from "../../ui";
import type { RunStatus, RunSummary } from "../api";
import { runCounts } from "./catalogModel.ts";
import "../../../styles/editor.css";

interface Props { runs: RunSummary[]; selected: string | null; run: RunStatus | null; onSelect: (id: string | null) => void }

const tone = (s: string) => (s === "COMPLETED" ? "success" : s === "FAILED" ? "danger" : s === "PAUSED" ? "warning" : undefined);

/** Histórico de execuções: clicar numa execução pinta o canvas com o resultado dela. */
export function RunPanel({ runs, selected, run, onSelect }: Props) {
  const { t } = useT();
  const counts = runCounts(run?.stages);
  return (
    <section className="runpanel" aria-label={t("workflows.runs")}>
      <header className="runpanel-head">
        <strong>{t("workflows.runs")}</strong>
        {selected && run && (
          <span className="runpanel-sum">{Object.entries(counts).map(([k, n]) => `${n} ${t(`workflows.status.${k}` as never)}`).join(" · ")}</span>
        )}
        {selected && <button type="button" className="link-btn" onClick={() => onSelect(null)}>{t("workflows.ed.runs.clear")}</button>}
      </header>
      {runs.length === 0 ? <EmptyState message={t("workflows.noRuns")} /> : (
        <ul className="runpanel-list">
          {runs.map((r) => (
            <li key={r.id}>
              <button type="button" className="wf-run" aria-pressed={selected === r.id} onClick={() => onSelect(selected === r.id ? null : r.id)}>
                <span className="wf-code">{r.id.slice(0, 8)}</span>
                <span>{new Date(r.created_at).toLocaleString()}</span>
                <span className="wf-run-status"><Badge tone={tone(r.status)}>{t(`workflows.status.${r.status}` as never)}</Badge></span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
