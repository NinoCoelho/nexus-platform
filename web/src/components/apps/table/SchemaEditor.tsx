// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * SchemaEditor — modal UI for editing a data-table's schema.
 *
 * Add/remove/rename columns and change field kinds. Saves via PUT
 * /vault/datatable/schema. Existing rows are preserved by the backend;
 * renames here are *not* migrated — the new column appears empty and
 * the old key is left orphaned in row YAML. Tradeoff for simplicity.
 */

import { useState } from "react";
import { Button } from "../../Button";
import { Dialog } from "../../ui";
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useT } from "../../../i18n";
import "../form/at-form.css";
import type { FieldKind, FieldSchema, RollupAggregate } from "../types/form";

interface Props {
  initialTitle?: string;
  initialFields: FieldSchema[];
  onSave: (title: string, fields: FieldSchema[]) => void | Promise<void>;
  onCancel: () => void;
}

import { fieldKindLabel, rollupAggLabel } from "../types/labels";

const KINDS: FieldKind[] = [
  "text", "textarea", "number", "boolean",
  "select", "multiselect", "date", "vault-link", "formula", "rollup", "ref",
];

const ROLLUP_AGGREGATES: RollupAggregate[] = ["sum", "count", "avg", "min", "max"];

export default function SchemaEditor({ initialTitle, initialFields, onSave, onCancel }: Props) {
  const { t } = useT();
  const [title, setTitle] = useState(initialTitle ?? "");
  const [fields, setFields] = useState<FieldSchema[]>(() =>
    initialFields.map((f) => ({ ...f })),
  );
  const [saving, setSaving] = useState(false);

  function update(idx: number, patch: Partial<FieldSchema>) {
    setFields((arr) => arr.map((f, i) => (i === idx ? { ...f, ...patch } : f)));
  }
  function remove(idx: number) {
    setFields((arr) => arr.filter((_, i) => i !== idx));
  }
  function move(idx: number, dir: -1 | 1) {
    setFields((arr) => {
      const next = [...arr];
      const j = idx + dir;
      if (j < 0 || j >= next.length) return arr;
      [next[idx], next[j]] = [next[j], next[idx]];
      return next;
    });
  }
  function add() {
    setFields((arr) => [...arr, { name: `col${arr.length + 1}`, kind: "text" }]);
  }

  async function handleSave() {
    const cleaned = fields
      .filter((f) => f.name.trim())
      .map((f) => ({ ...f, name: f.name.trim() }));
    setSaving(true);
    try {
      await onSave(title.trim(), cleaned);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open
      wide
      title={t("apps.schema.title")}
      onClose={onCancel}
      actions={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={saving}>
            {t("common.cancel")}
          </Button>
          <Button variant="primary" onClick={handleSave} loading={saving}>
            {saving ? t("apps.widget.saving") : t("apps.csv.saveSchema")}
          </Button>
        </>
      }
    >
      <div className="at-dt-schema">
        <div className="at-dt-schema-row">
          <label className="at-dt-schema-label">{t("apps.schema.titleLabel")}</label>
          <input
            className="at-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={t("apps.schema.titlePh")}
          />
        </div>

        <div className="at-dt-schema-fields">
          <div className="at-dt-schema-fields-head">
            <span>{t("apps.addOp.name")}</span>
            <span>{t("apps.schema.label")}</span>
            <span>{t("apps.addOp.type")}</span>
            <span>{t("apps.schema.optionsCol")}</span>
            <span>{t("apps.schema.required")}</span>
            <span></span>
          </div>
          {fields.map((f, i) => (
            <div key={i} className="at-dt-schema-field">
              <input
                className="at-input"
                value={f.name}
                onChange={(e) => update(i, { name: e.target.value })}
                placeholder={t("apps.schema.namePh")}
              />
              <input
                className="at-input"
                value={f.label ?? ""}
                onChange={(e) => update(i, { label: e.target.value })}
                placeholder={t("apps.schema.labelPh")}
              />
              <select
                className="at-input"
                value={f.kind ?? "text"}
                onChange={(e) => update(i, { kind: e.target.value as FieldKind })}
              >
                {KINDS.map((k) => <option key={k} value={k}>{fieldKindLabel(k, t)}</option>)}
              </select>
              {f.kind === "formula" ? (
                <input
                  className="at-input"
                  value={f.formula ?? ""}
                  onChange={(e) => update(i, { formula: e.target.value })}
                  placeholder={t("apps.schema.formulaPh")}
                />
              ) : f.kind === "rollup" ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                  <div style={{ display: "flex", gap: 4 }}>
                    <input
                      className="at-input"
                      style={{ flex: 2 }}
                      value={f.rollup_target_table ?? ""}
                      onChange={(e) => update(i, { rollup_target_table: e.target.value })}
                      placeholder="./items.md"
                      title={t("apps.schema.detailPathTitle")}
                    />
                    <input
                      className="at-input"
                      style={{ flex: 1 }}
                      value={f.rollup_relation_field ?? ""}
                      onChange={(e) => update(i, { rollup_relation_field: e.target.value })}
                      placeholder={t("apps.schema.fkPh")}
                      title={t("apps.schema.fkTitle")}
                    />
                    <select
                      className="at-input"
                      style={{ flex: 1 }}
                      value={f.rollup_aggregate ?? "sum"}
                      onChange={(e) => update(i, { rollup_aggregate: e.target.value as RollupAggregate })}
                      title={t("apps.schema.aggTitle")}
                    >
                      {ROLLUP_AGGREGATES.map((a) => <option key={a} value={a}>{rollupAggLabel(a, t)}</option>)}
                    </select>
                    <input
                      className="at-input"
                      style={{ flex: 1 }}
                      value={f.rollup_source_field ?? ""}
                      onChange={(e) => update(i, { rollup_source_field: e.target.value })}
                      placeholder={t("apps.schema.fieldPh")}
                      title={t("apps.schema.aggFieldTitle")}
                      disabled={f.rollup_aggregate === "count"}
                    />
                  </div>
                  <input
                    className="at-input"
                    value={f.rollup_filter ?? ""}
                    onChange={(e) => update(i, { rollup_filter: e.target.value || undefined })}
                    placeholder={t("apps.schema.filterPh")}
                    title={t("apps.schema.filterTitle")}
                  />
                </div>
              ) : (f.kind === "select" || f.kind === "multiselect") ? (
                <input
                  className="at-input"
                  value={(f.choices ?? []).join(",")}
                  onChange={(e) => update(i, {
                    choices: e.target.value.split(",").map((s) => s.trim()).filter(Boolean),
                  })}
                  placeholder="a,b,c"
                />
              ) : f.kind === "ref" ? (
                <div style={{ display: "flex", gap: 4 }}>
                  <input
                    className="at-input"
                    style={{ flex: 2 }}
                    value={f.target_table ?? ""}
                    onChange={(e) => update(i, { target_table: e.target.value })}
                    placeholder={t("apps.schema.targetPh")}
                    title={t("apps.schema.targetTitle")}
                  />
                  <select
                    className="at-input"
                    style={{ flex: 1 }}
                    value={f.cardinality ?? "one"}
                    onChange={(e) => update(i, { cardinality: e.target.value as "one" | "many" })}
                    title={t("apps.schema.cardTitle")}
                  >
                    <option value="one">one</option>
                    <option value="many">many</option>
                  </select>
                </div>
              ) : (
                <input className="at-input" disabled value="" />
              )}
              <input
                type="checkbox"
                checked={!!f.required}
                onChange={(e) => update(i, { required: e.target.checked })}
              />
              <div className="at-dt-schema-field-actions">
                <button className="at-action-btn" type="button" onClick={() => move(i, -1)} aria-label={t("apps.schema.moveUp")}><ChevronUp size={14} /></button>
                <button className="at-action-btn" type="button" onClick={() => move(i, 1)} aria-label={t("apps.schema.moveDown")}><ChevronDown size={14} /></button>
                <button
                  className="at-action-btn at-action-btn--delete"
                  aria-label={t("apps.csv.colRemove")}
                  type="button"
                  onClick={() => remove(i)}
                >
                  <X size={14} />
                </button>
              </div>
            </div>
          ))}
        </div>

        <button className="at-pill" type="button" onClick={add}>
          {t("apps.schema.addColumn")}
        </button>

      </div>
    </Dialog>
  );
}
