// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import ChartBlock from "../markdown/ChartBlock";
import { buildChartFence, type ChartProposal, type ChartSpec, type MdTable } from "../markdown/chartSpec";
import { errorMessage, useT } from "../../i18n";

/** Proposes charts (1 LLM call) for a table in the .md; the user ticks the ones they want. */
export default function VisualizeDialog({
  table, onClose, onAdd,
}: { table: MdTable | null; onClose: () => void; onAdd: (fences: string[]) => Promise<void> | void }) {
  const { t } = useT();
  const [items, setItems] = useState<ChartProposal[] | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!table) return;
    setItems(null);
    setPicked(new Set());
    try {
      const r = await api<{ proposals: ChartProposal[] }>("POST", "/api/vault/visualize/propose", {
        headers: table.headers, rows: table.rows.slice(0, 20), total_rows: table.rows.length,
      });
      setItems(r.proposals);
    } catch (e) {
      toast(errorMessage(e), "error");
      setItems([]);
    }
  }, [table]);
  useEffect(() => { void load(); }, [load]);

  const toggle = (i: number) => setPicked((s) => { const n = new Set(s); if (n.has(i)) n.delete(i); else n.add(i); return n; });

  async function add() {
    if (!items) return;
    setBusy(true);
    try {
      await onAdd(items.filter((_, i) => picked.has(i)).map(buildChartFence));
    } finally { setBusy(false); }
  }

  return (
    <Dialog open={!!table} wide title={t("vault.chart.title")} onClose={onClose}
      actions={<>
        <Button variant="ghost" onClick={() => void load()} disabled={items === null}>{t("vault.chart.retry")}</Button>
        <Button onClick={() => void add()} disabled={busy || picked.size === 0}>{t("vault.chart.add")}</Button>
      </>}>
      {items === null && <p className="vault-move-hint">{t("vault.chart.loading")}</p>}
      {items?.length === 0 && <p className="vault-move-hint">{t("vault.chart.empty")}</p>}
      {table && items?.map((p, i) => (
        <label key={i} className="vault-viz-item">
          <input type="checkbox" checked={picked.has(i)} onChange={() => toggle(i)} />
          <span className="vault-viz-body">
            {p.why && <small>{p.why}</small>}
            <ChartBlock spec={{ type: p.type, x: p.x, ys: p.y, title: p.title, from: "table" } as ChartSpec} table={table} />
          </span>
        </label>
      ))}
    </Dialog>
  );
}
