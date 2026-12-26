// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { hasKey, useT, type I18nKey } from "../../../i18n";
import { Button } from "../../Button";
import { Input } from "../../Input";
import { Dialog } from "../../ui";
import type { TriggerDef } from "../api";
import { ID_RE } from "../canvasModel.ts";
import { Braces, Clock, Folder, Globe, Kanban, Mail, Plug, Play, Satellite, Workflow, type LucideIcon } from "lucide-react";
import "../../../styles/editor.css";

interface Props { open: boolean; triggerCatalog: Record<string, TriggerDef>; taken: string[]; onCreate: (id: string, trigger: string) => void; onClose: () => void }

const ORDER = ["manual", "cron", "webhook", "kanban", "vault", "flow", "hook", "satellite", "m365", "google", "api"];
const ICONS: Record<string, LucideIcon> = {
  manual: Play, cron: Clock, webhook: Globe, kanban: Kanban, vault: Folder,
  flow: Workflow, hook: Plug, satellite: Satellite, m365: Mail, google: Mail, api: Braces,
};

/** Name + initial trigger (cards). Opens the visual editor already with the trigger and the "+" for the first step. */
export function NewWorkflowDialog({ open, triggerCatalog, taken, onCreate, onClose }: Props) {
  const { t } = useT();
  const [id, setId] = useState("");
  const [trigger, setTrigger] = useState("manual");
  const bad = id !== "" && (!ID_RE.test(id) || taken.includes(id));
  // Short translated text; a trigger type this build does not know falls back to the server's description.
  const describe = (k: string) => {
    const key = `workflows.ed.new.desc.${k}`;
    return hasKey(key) ? t(key as I18nKey) : triggerCatalog[k].description;
  };
  return (
    <Dialog open={open} title={t("workflows.new")} onClose={onClose} wide
      actions={<><Button onClick={onClose}>{t("workflows.ed.code.cancel")}</Button><Button variant="primary" disabled={!id || bad} onClick={() => onCreate(id, trigger)}>{t("workflows.create")}</Button></>}>
      <Input label={t("workflows.ed.new.name")} value={id} placeholder={t("workflows.newPlaceholder")} onChange={(e) => setId(e.target.value.trim())}
        error={bad ? (taken.includes(id) ? t("workflows.ed.new.taken") : t("workflows.ed.new.badId")) : undefined} autoFocus />
      <div className="field trig-field"><span className="label">{t("workflows.ed.new.trigger")}</span>
        <div className="trig-cards" role="radiogroup" aria-label={t("workflows.ed.new.trigger")}>
          {ORDER.filter((k) => triggerCatalog[k]).map((k) => {
            const I = ICONS[k] ?? Play;
            return (
              <button key={k} type="button" role="radio" aria-checked={trigger === k} className={`trig-card ${trigger === k ? "active" : ""}`} onClick={() => setTrigger(k)}>
                <span className="trig-card-head"><I size={15} aria-hidden /><strong>{triggerCatalog[k].label}</strong></span>
                <small>{describe(k)}</small>
              </button>
            );
          })}
        </div></div>
    </Dialog>
  );
}
