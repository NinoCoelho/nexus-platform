// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { Dialog } from "../../ui";
import { workflows } from "../api";
import type { WfDoc } from "../canvasModel.ts";
import "../../../styles/editor.css";

interface Props { open: boolean; yaml: string; onApply: (doc: WfDoc) => void; onClose: () => void }

/** Workflow code (YAML): closed by default. "Apply" has the server read the text and returns the document to the visual editor. */
export function CodeModal({ open, yaml, onApply, onClose }: Props) {
  const { t } = useT();
  const [text, setText] = useState(yaml);
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setText(yaml); setErrors([]); } }, [open, yaml]);

  const apply = async () => {
    setBusy(true);
    try {
      const r = await workflows.parse(text);
      if (!r.ok || !r.doc) { setErrors(r.errors); return; }
      onApply(r.doc as WfDoc);
      onClose();
    } catch (e) { setErrors([String((e as Error).message ?? e)]); } finally { setBusy(false); }
  };
  const validate = async () => {
    setBusy(true);
    try { const r = await workflows.validate(text); setErrors(r.ok ? [] : r.errors); if (r.ok) setErrors([t("workflows.validOk")]); }
    catch (e) { setErrors([String((e as Error).message ?? e)]); } finally { setBusy(false); }
  };

  return (
    <Dialog open={open} title={t("workflows.ed.code.title")} onClose={onClose} wide
      actions={<><Button onClick={onClose}>{t("workflows.ed.code.cancel")}</Button><Button onClick={() => void validate()} disabled={busy}>{t("workflows.validate")}</Button><Button variant="primary" onClick={() => void apply()} disabled={busy || text === yaml}>{t("workflows.ed.code.apply")}</Button></>}>
      <p className="help">{t("workflows.ed.code.hint")}</p>
      <textarea className="wf-yaml wfx-yaml" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} aria-label={t("workflows.yaml")} />
      {errors.length > 0 && <ul className="wf-errors">{errors.map((m, i) => <li key={i}>{m}</li>)}</ul>}
    </Dialog>
  );
}
