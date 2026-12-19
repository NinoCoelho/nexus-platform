// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { Combobox } from "../../Popover";
import { Dialog } from "../../ui";
import type { Connector, TriggerDef } from "../api";
import type { WfDoc } from "../canvasModel.ts";
import { mutatingSteps, parsePayload, payloadsFor } from "./catalogModel.ts";
import "../../../styles/editor.css";

export interface TestSample { input: Record<string, unknown>; event?: Record<string, unknown>; body?: Record<string, unknown> }
interface Props {
  open: boolean;
  doc: WfDoc;
  catalog: Connector[];
  triggerCatalog: Record<string, TriggerDef>;
  dirty: boolean;
  /** Id da etapa selecionada em "Testar esta etapa": só ela executa (upstream vem dos pins). */
  stage?: string | null;
  /** "Executar gatilho": só coleta o exemplo do gatilho; nenhuma etapa roda. */
  triggerOnly?: boolean;
  onRun: (s: TestSample) => void;
  onClose: () => void;
}

/** Testar: escolhe o gatilho a simular, edita o payload de exemplo e avisa o que será executado de verdade. */
export function TestDialog({ open, doc, catalog, triggerCatalog, dirty, stage, triggerOnly, onRun, onClose }: Props) {
  const { t } = useT();
  const payloads = useMemo(() => payloadsFor(doc, triggerCatalog), [doc, triggerCatalog]);
  const risky = useMemo(() => (triggerOnly ? [] : mutatingSteps(doc, catalog).filter((r) => !stage || r.id === stage)), [doc, catalog, stage, triggerOnly]);
  const [which, setWhich] = useState(payloads[0]?.trigger ?? "manual");
  const [text, setText] = useState("{}");
  const current = payloads.find((p) => p.trigger === which) ?? payloads[0];
  useEffect(() => { if (open) { setWhich(payloads[0]?.trigger ?? "manual"); setText(JSON.stringify(payloads[0]?.sample ?? {}, null, 2)); } }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const parsed = parsePayload(text);

  const run = () => {
    if (!parsed.ok || !current) return;
    onRun(current.kind === "event" ? { input: {}, event: parsed.value } : current.kind === "body" ? { input: {}, body: parsed.value } : { input: parsed.value });
  };
  const fieldLabel = current?.kind === "event" ? "trigger.event" : current?.kind === "body" ? "trigger.body" : "trigger.input";

  return (
    <Dialog open={open} title={triggerOnly ? t("workflows.ed.test.triggerTitle") : stage ? t("workflows.ed.test.stageTitle") : t("workflows.ed.test.title")} onClose={onClose} wide
      actions={<><Button onClick={onClose}>{t("workflows.ed.code.cancel")}</Button>
        <Button variant="primary" disabled={!parsed.ok} onClick={run}>{triggerOnly ? t("workflows.ed.test.triggerRun") : stage ? t("workflows.ed.test.stageRun") : risky.length ? t("workflows.ed.test.runReal") : t("workflows.ed.test.run")}</Button></>}>
      <p className="help">{triggerOnly ? t("workflows.ed.test.triggerIntro") : stage ? t("workflows.ed.test.stageIntro") : t("workflows.ed.test.intro")}</p>
      {risky.length > 0 && (
        <div className="wf-banner warn" role="alert">
          <strong>{t("workflows.ed.test.warn")}</strong>
          <ul>{risky.map((r) => <li key={r.id}><code>{r.id}</code> · {r.label}</li>)}</ul>
        </div>
      )}
      {dirty && <p className="help">{t("workflows.ed.test.willSave")}</p>}
      {payloads.length > 1 && (
        <div className="field"><span className="label">{t("workflows.ed.test.simulate")}</span>
          <Combobox aria-label={t("workflows.ed.test.simulate")} value={which}
            options={payloads.map((p) => ({ value: p.trigger, label: triggerCatalog[p.trigger]?.label ?? p.trigger }))}
            onChange={(v) => { setWhich(v); setText(JSON.stringify(payloads.find((p) => p.trigger === v)?.sample ?? {}, null, 2)); }} /></div>
      )}
      <div className="field"><label htmlFor="test-payload">{t("workflows.ed.test.payload", { field: fieldLabel })}</label>
        <textarea id="test-payload" className={`input textarea mono ${parsed.ok ? "" : "invalid"}`} rows={9} spellCheck={false} value={text}
          aria-invalid={!parsed.ok || undefined} onChange={(e) => setText(e.target.value)} />
        {!parsed.ok && <span className="error-text">{t("workflows.ed.jsonInvalid")}</span>}</div>
    </Dialog>
  );
}
