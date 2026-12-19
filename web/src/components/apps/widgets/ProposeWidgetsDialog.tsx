// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../../api";
import { Button } from "../../Button";
import { Dialog, toast } from "../../ui";
import { addWidget, executeWidget, previewWidget, type DashboardWidget, type WidgetQueryResult } from "../api/dashboard";
import { getVizComponent } from "./viz";
import { errorMessage, useT } from "../../../i18n";

interface Proposal { type: string; x: string; y: string[]; title: string; why: string; widget: DashboardWidget }

function Preview({ folder, widget }: { folder: string; widget: DashboardWidget }) {
  const [res, setRes] = useState<WidgetQueryResult | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    previewWidget(folder, widget).then(setRes).catch((e) => setErr(errorMessage(e)));
  }, [folder, widget]);
  if (err || res?.error) return <p className="vault-move-hint">{err || res?.error}</p>;
  if (!res) return <p className="vault-move-hint">…</p>;
  const Viz = getVizComponent(widget.viz_type);
  return (
    <Suspense fallback={null}>
      <Viz columns={res.columns} rows={res.rows} config={widget.viz_config ?? {}} height={220} />
    </Suspense>
  );
}

/** Proposes charts (1 LLM call) for a CSV or data-table; the chosen ones become widgets of the folder's dashboard. */
export default function ProposeWidgetsDialog({
  path, open, onClose,
}: { path: string; open: boolean; onClose: () => void }) {
  const { t } = useT();
  const [items, setItems] = useState<Proposal[] | null>(null);
  const [folder, setFolder] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const adding = useRef(false); // synchronous lock: a double click does not trigger two writes

  const load = useCallback(async () => {
    setItems(null);
    setPicked(new Set());
    try {
      const r = await api<{ proposals: Proposal[]; folder: string }>("POST", "/api/vault/visualize/propose", { source: { path } });
      setFolder(r.folder);
      setItems(r.proposals);
    } catch (e) {
      toast(errorMessage(e), "error");
      setItems([]);
    }
  }, [path]);
  useEffect(() => { if (open) void load(); }, [open, load]);

  const toggle = (i: number) => setPicked((s) => { const n = new Set(s); if (n.has(i)) n.delete(i); else n.add(i); return n; });

  async function add() {
    if (!items || adding.current) return;
    adding.current = true;
    setBusy(true);
    try {
      const chosen = items.filter((_, i) => picked.has(i));
      for (const p of chosen) {
        await addWidget(folder, p.widget);
        await executeWidget(folder, p.widget.id);
      }
      toast(t("vault.chart.widgetsAdded", { n: chosen.length }), "success");
      onClose();
      // Leva direto ao painel da pasta, onde os widgets aparecem.
      window.location.hash = `#/apps/${encodeURIComponent(folder)}`;
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally { adding.current = false; setBusy(false); }
  }

  return (
    <Dialog open={open} wide title={t("vault.chart.widgetsTitle")} onClose={onClose}
      actions={<>
        <Button variant="ghost" onClick={() => void load()} disabled={items === null}>{t("vault.chart.retry")}</Button>
        <Button onClick={() => void add()} disabled={busy || picked.size === 0}>{t("vault.chart.addWidgets")}</Button>
      </>}>
      {items === null && <p className="vault-move-hint">{t("vault.chart.loading")}</p>}
      {items?.length === 0 && <p className="vault-move-hint">{t("vault.chart.empty")}</p>}
      {items?.map((p, i) => (
        <label key={p.widget.id} className="vault-viz-item">
          <input type="checkbox" checked={picked.has(i)} onChange={() => toggle(i)} />
          <span className="vault-viz-body">
            <strong>{p.widget.title}</strong>
            {p.why && <small>{p.why}</small>}
            <Preview folder={folder} widget={p.widget} />
          </span>
        </label>
      ))}
    </Dialog>
  );
}
