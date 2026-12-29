// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import EventQueue from "../components/events/EventQueue";
import { FeatureDisabledError, workflows, type TriggerDef, type WorkflowSummary } from "../components/workflows/api";
import type { WfDoc } from "../components/workflows/canvasModel";
import { NewWorkflowDialog } from "../components/workflows/editor/NewWorkflowDialog";
import { TRIGGER_DEFAULTS } from "../components/workflows/editor/editorModel";
import WorkflowEditor from "../components/workflows/editor/WorkflowEditor";
import { errorMessage, useT } from "../i18n";
import "../styles/events.css";
import "../styles/workflows.css";

export default function Workflows() {
  const { t } = useT();
  const [items, setItems] = useState<WorkflowSummary[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState<WfDoc | undefined>(undefined);
  const [loaded, setLoaded] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [trigCat, setTrigCat] = useState<Record<string, TriggerDef>>({});
  const [view, setView] = useState<"list" | "queue">("list");

  const refresh = useCallback(async () => {
    try {
      setItems(await workflows.list());
      setDenied(false);
    } catch (e) {
      if (e instanceof FeatureDisabledError) setDenied(true);
      else setError(errorMessage(e));
    } finally { setLoaded(true); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  const startNew = async () => {
    setError("");
    try { setTrigCat(await workflows.triggerCatalog()); setCreating(true); } catch (e) { setError(errorMessage(e)); }
  };
  const create = (id: string, trigger: string) => {
    setCreating(false);
    setDraft({ id, name: id, triggers: [{ type: trigger, ...(TRIGGER_DEFAULTS[trigger] ?? {}) }], stages: [] });
    setOpen(id);
  };

  if (open) {
    return <WorkflowEditor key={open} id={open} draft={draft} onBack={() => { setOpen(null); setDraft(undefined); void refresh(); }} />;
  }

  return (
    <div className="wf">
      <header className="wf-head">
        <h2 className="wf-title">{t("workflows.title")}</h2>
        {!denied && <Button variant="primary" size="compact" onClick={() => void startNew()}>{t("workflows.new")}</Button>}
      </header>
      {denied && <p className="wf-note">{t("workflows.disabledGroup")}</p>}
      {!denied && (
        <nav className="wf-tabs">
          {(["list", "queue"] as const).map((v) => (
            <Button key={v} size="compact" variant={view === v ? "primary" : "ghost"} aria-pressed={view === v}
              onClick={() => setView(v)}>
              {t(v === "list" ? "workflows.title" : "workflows.queue.title")}
            </Button>
          ))}
        </nav>
      )}
      {!denied && view === "queue" && <EventQueue />}
      {!denied && view === "list" && (
        <>
          {error && <p className="wf-banner err" role="alert">{error}</p>}
          {loaded && items.length === 0 && <p className="wf-note">{t("workflows.empty")}</p>}
          <ul className="wf-list">
            {items.map((w) => (
              <li key={w.id}>
                <button type="button" className="wf-item" onClick={() => setOpen(w.id)}>
                  <span className="wf-item-id">{w.name || w.id}</span>
                  {!w.valid ? <span className="wf-badge bad">{t("workflows.invalid")}</span>
                    : <span className={`wf-badge ${w.enabled ? "" : "off"}`}>{w.enabled ? t("workflows.enabled") : t("workflows.inactive")}</span>}
                  <span className="wf-item-meta">
                    {w.valid && `${t("workflows.stages", { n: w.stages ?? 0 })}${w.triggers?.length ? ` · ${w.triggers.join(", ")}` : ""}`}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      <NewWorkflowDialog open={creating} triggerCatalog={trigCat} taken={items.map((w) => w.id)} onCreate={create} onClose={() => setCreating(false)} />
    </div>
  );
}
