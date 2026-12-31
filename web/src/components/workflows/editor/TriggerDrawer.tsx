// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../../../api";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { Drawer } from "../../Drawer";
import { Combobox } from "../../Popover";
import { toast } from "../../ui";
import { kanban, type Board, type BoardSummary } from "../../kanban/api";
import { fetchSatelliteDevices, type SatelliteDevice } from "../../settings/satelliteApi";
import { workflows as wfApi, type TriggerDef, type WorkflowSummary } from "../api";
import type { WfDoc } from "../canvasModel.ts";
import { CronPicker } from "./CronPicker";
import { GoogleAccountField, GoogleDriveField } from "./GoogleDriveField";
import { M365LibraryField } from "./M365LibraryField";
import { SchemaForm, type Widgets } from "./SchemaForm";
import { setTrigger, triggersOf } from "./editorModel.ts";
import "../../../styles/editor.css";
import { useConfirm } from "../../../hooks/useConfirm";

interface Props {
  doc: WfDoc;
  index: number;
  workflowId: string;
  triggerCatalog: Record<string, TriggerDef>;
  all: WorkflowSummary[];
  webhookPath: string | null;
  enabled: boolean;
  dirty: boolean;
  onChange: (doc: WfDoc) => void;
  onRemove: (index: number) => void;
  onClose: () => void;
  onRotated: (path: string) => void;
}

/** fnmatch-style glob (the engine uses fnmatchcase: `*` also crosses `/`). */
export const globToRegExp = (g: string) =>
  new RegExp(`^${g.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")}$`);

/** Sensors the user's satellites announce: the picked device's own, or the union (deduped by name) with device names as hint. */
export function sensorChoices(devices: SatelliteDevice[], deviceId: string) {
  const byName = new Map<string, { kind: string; metric: string; on: string[] }>();
  for (const d of deviceId ? devices.filter((x) => x.device_id === deviceId) : devices) {
    for (const s of d.sensors ?? []) {
      const e = byName.get(s.name) ?? { kind: s.kind, metric: s.metric, on: [] };
      e.on.push(d.alias || d.name);
      byName.set(s.name, e);
    }
  }
  return [...byName].map(([name, e]) => ({ value: name, label: name, hint: [`${e.kind} · ${e.metric}`, ...(deviceId ? [] : [e.on.join(", ")])].join(" · ") }));
}

const copy = async (s: string, ok: string) => { try { await navigator.clipboard.writeText(s); toast(ok, "success"); } catch { toast(s, "error"); } };

export function TriggerDrawer({ doc, index, workflowId, triggerCatalog, all, webhookPath, enabled, dirty, onChange, onRemove, onClose, onRotated }: Props) {
  const { t } = useT();
  const trig = triggersOf(doc)[index];
  const def = trig ? triggerCatalog[trig.type] : undefined;
  const type = trig?.type;
  const [boards, setBoards] = useState<BoardSummary[]>([]);
  const [board, setBoard] = useState<Board | null>(null);
  const [devices, setDevices] = useState<SatelliteDevice[]>([]);
  const [files, setFiles] = useState<string[]>([]);

  useEffect(() => { if (type === "kanban") kanban.listBoards().then(setBoards).catch(() => setBoards([])); }, [type]);
  useEffect(() => {
    if (type !== "kanban" || !trig?.board) { setBoard(null); return; }
    let stop = false;
    kanban.getBoard(String(trig.board)).then((b) => { if (!stop) setBoard(b); }).catch(() => { if (!stop) setBoard(null); });
    return () => { stop = true; };
  }, [type, trig?.board]);
  useEffect(() => { if (type === "hook" || type === "satellite") fetchSatelliteDevices().then(setDevices).catch(() => setDevices([])); }, [type]);
  useEffect(() => {
    if (type !== "vault") return;
    api<{ path: string; type: string }[]>("GET", "/api/vault/tree").then((r) => setFiles((Array.isArray(r) ? r : []).filter((e) => e.type === "file").map((e) => e.path))).catch(() => setFiles([]));
  }, [type]);

  const preview = useMemo(() => {
    if (type !== "vault" || !trig?.path) return null;
    try { const re = globToRegExp(String(trig.path)); const hit = files.filter((f) => re.test(f)); return { total: hit.length, sample: hit.slice(0, 6) }; } catch { return null; }
  }, [type, trig?.path, files]);

  const [confirm, confirmEl] = useConfirm();
  if (!trig || !def) return null;
  const set = (v: Record<string, unknown>) => onChange(setTrigger(doc, index, { type: trig.type, ...v }));
  const { type: _t, ...config } = trig;
  // m365/google: show only the filters of the chosen event (and drop the other event's keys on switch)
  const M365_KEYS: Record<string, string[]> = {
    "calendar.upcoming": ["event", "minutes_before"],
    "mail.sent": ["event", "mailbox", "to", "subject", "has_attachments"],
    "teams.message": ["event", "chat_id", "team_id", "channel_id", "from", "mentions_me", "include_own"],
    "file.changed": ["event", "drive_id", "folder", "kind", "name", "include_own"],
  };
  const m365Keys = type === "m365" || type === "google"
    ? [...(M365_KEYS[String(config.event)] ?? ["event", "mailbox", "from", "subject", "importance", "has_attachments"]), "account"] // only google's schema has it
    : null;
  const schemaProps = def.config_schema.properties ?? {};
  const formSchema = m365Keys ? { ...def.config_schema, properties: Object.fromEntries(Object.entries(schemaProps).filter(([k]) => m365Keys.includes(k))) } : def.config_schema;
  const setForm = (v: Record<string, unknown>) => set(m365Keys ? Object.fromEntries(Object.entries(v).filter(([k]) => !(k in schemaProps) || m365Keys.includes(k))) : v);

  const sensorOptions = sensorChoices(devices, trig.device ? String(trig.device) : "");

  const widgets: Widgets = {
    "m365-drive": ({ value, onChange: oc, label }) => (
      <M365LibraryField label={label} value={String(value ?? "")} onChange={oc}
        onPick={({ drive_id, folder }) => { const { folder: _old, ...rest } = config; setForm({ ...rest, drive_id, ...(folder ? { folder } : {}) }); }} />
    ),
    "google-account": ({ value, onChange: oc, label }) => <GoogleAccountField label={label} value={String(value ?? "")} onChange={oc} />,
    "google-drive": ({ value, onChange: oc, label }) => (
      <GoogleDriveField label={label} value={String(value ?? "")} account={String(config.account ?? "")} onChange={oc}
        onPick={({ folder, ...pick }) => { const { folder: _old, ...rest } = config; setForm({ ...rest, ...pick, ...(folder ? { folder } : {}) }); }} />
    ),
    cron: ({ value, onChange: oc }) => <CronPicker value={String(value ?? "")} onChange={oc} />,
    board: ({ value, onChange: oc, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => { oc(v || undefined); }}
        options={boards.map((b) => ({ value: b.path, label: b.title || b.path, hint: b.path }))} />
    ),
    lane: ({ value, onChange: oc, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => oc(v || undefined)}
        options={(board?.lanes ?? []).map((l) => ({ value: l.title, label: l.title }))} placeholder={board ? undefined : t("workflows.ed.trig.pickBoardFirst")} />
    ),
    "vault-glob": ({ value, onChange: oc, label }) => (
      <>
        <input className="input mono" aria-label={label} value={String(value ?? "")} placeholder="inbox/*.md" onChange={(e) => oc(e.target.value || undefined)} />
        {preview && (
          <div className="help">{t("workflows.ed.trig.matches", { n: preview.total })}
            {preview.sample.length > 0 && <ul className="cron-next">{preview.sample.map((f) => <li key={f} className="mono">{f}</li>)}</ul>}</div>
        )}
      </>
    ),
    workflow: ({ value, onChange: oc, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => oc(v || undefined)}
        options={all.filter((w) => w.id !== workflowId).map((w) => ({ value: w.id, label: w.name || w.id, hint: w.id }))} />
    ),
    device: ({ value, onChange: oc, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} onChange={(v) => oc(v || undefined)}
        options={[{ value: "", label: t("workflows.ed.trig.anyDevice") }, ...devices.map((d) => ({ value: d.device_id, label: d.alias || d.name, hint: d.hostname ?? undefined }))]} />
    ),
    "hook-name": ({ value, onChange: oc, label }) => <input className="input mono" aria-label={label} value={String(value ?? "")} placeholder="deploy" onChange={(e) => oc(e.target.value || undefined)} />,
    sensor: ({ value, onChange: oc, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => oc(v || undefined)}
        options={sensorOptions} placeholder={sensorOptions.length ? undefined : t("workflows.ed.trig.sensorNone")} />
    ),
  };

  const rotate = async () => {
    if (!(await confirm({ title: t("workflows.ed.trig.rotate"), message: t("workflows.ed.trig.rotateConfirm"), confirmLabel: t("workflows.ed.trig.rotate") }))) return;
    await wfApi.rotateWebhook(workflowId)
      .then((r) => { onRotated(r.webhook_path); toast(t("workflows.ed.trig.rotated"), "success"); })
      .catch((e) => toast(String(e.message ?? e), "error"));
  };

  const events = Object.entries(def.event_shape);
  let extra: ReactNode = null;
  if (type === "webhook") {
    extra = (
      <div className="field">
        <span className="label">{t("workflows.ed.trig.webhookPath")}</span>
        {webhookPath && enabled && !dirty ? (
          <>
            <code className="wfx-code">{webhookPath}</code>
            <div className="trig-actions">
              <Button size="compact" onClick={() => void copy(webhookPath, t("workflows.ed.trig.copied"))}>{t("workflows.ed.trig.copy")}</Button>
              <Button size="compact" onClick={() => void rotate()}>{t("workflows.ed.trig.rotate")}</Button>
            </div>
          </>
        ) : <p className="help">{t("workflows.ed.trig.webhookNeedsSave")}</p>}
        <p className="help">{t("workflows.ed.trig.webhookNote")}</p>
      </div>
    );
  } else if (type === "hook") {
    const name = String(trig.hook || "<name>");
    extra = (
      <div className="field"><span className="label">{t("workflows.ed.trig.cli")}</span>
        <code className="wfx-code">{`nexus-satellite hook send ${name} --data '{"key":"value"}'`}</code>
        <Button size="compact" onClick={() => void copy(`nexus-satellite hook send ${name} --data '{"key":"value"}'`, t("workflows.ed.trig.copied"))}>{t("workflows.ed.trig.copy")}</Button></div>
    );
  } else if (type === "satellite") {
    extra = <p className="help">{t("workflows.ed.trig.sensorNote")}</p>;
  } else if (type === "m365") {
    extra = <p className="help">{t("workflows.ed.trig.m365Note")}</p>;
  } else if (type === "google") {
    extra = <p className="help">{t("workflows.ed.trig.googleNote")}</p>;
  } else if (type === "api" || type === "manual") {
    extra = <p className="help">{type === "api" ? t("workflows.ed.trig.apiNote", { id: workflowId }) : t("workflows.ed.trig.manualNote")}</p>;
  }

  return (
    <Drawer open modeless title={def.label} onClose={onClose} width={400}
      footer={<Button variant="destructive" size="compact" onClick={() => onRemove(index)}>{t("workflows.ed.trig.remove")}</Button>}>
      {confirmEl}
      <p className="help">{def.description}</p>
      <SchemaForm schema={formSchema} value={config} onChange={setForm} widgets={widgets} />
      {extra}
      {events.length > 0 && (
        <div className="field"><span className="label">{t("workflows.ed.trig.available")}</span>
          <ul className="trig-fields">{events.map(([k, ty]) => <li key={k}><code>{(type && ["kanban", "vault", "flow", "hook", "satellite", "m365", "google"].includes(type) ? "trigger.event." : "trigger.") + k}</code> <small>{ty}</small></li>)}</ul></div>
      )}
    </Drawer>
  );
}
