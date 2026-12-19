// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Formulário para definir uma nova ação do dashboard.
 * "chat" dispara uma sessão oculta do agente com um prompt; "form" abre um
 * formulário de nova linha pré-preenchido. No tipo form o usuário preenche o
 * próprio formulário da tabela alvo em vez de escrever JSON.
 */
import { useEffect, useMemo, useState } from "react";
import type { DashboardOperation, OperationKind } from "../../api/dashboard";
import { getVaultDataTable, type DataTable, type DatabaseTableSummary } from "../../api/datatable";
import type { FieldSchema } from "../../types/form";
import FormRenderer from "../../form/FormRenderer";
import { Button } from "../../../Button";
import { Input, Textarea } from "../../../Input";
import { Dialog } from "../../../ui";
import { useT, errorMessage } from "../../../../i18n";

interface Props {
  folder: string;
  tables: DatabaseTableSummary[];
  onSubmit: (op: DashboardOperation) => void | Promise<void>;
  onCancel: () => void;
}

function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60);
}

/** Só persiste campos que o usuário de fato preencheu. */
function compact(values: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(values)) {
    if (v === undefined || v === null) continue;
    if (typeof v === "string" && v === "") continue;
    if (Array.isArray(v) && v.length === 0) continue;
    out[k] = v;
  }
  return out;
}

export default function AddOperationModal({ tables, onSubmit, onCancel }: Props) {
  const { t } = useT();
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<OperationKind>("chat");
  const [table, setTable] = useState(tables[0]?.path ?? "");
  const [prompt, setPrompt] = useState("");
  const [preview, setPreview] = useState(false);
  const [prefill, setPrefill] = useState<Record<string, unknown>>({});
  const [tableSchema, setTableSchema] = useState<DataTable | null>(null);
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const id = useMemo(() => slug(label || "op"), [label]);
  const canSubmit = label.trim().length > 0 && (kind === "chat" || (kind === "form" && !!table));

  // O schema só é buscado quando o destino é um form; zera o pré-preenchimento
  // para valores de uma tabela não vazarem para outra.
  useEffect(() => {
    setPrefill({});
    if (kind !== "form" || !table) {
      setTableSchema(null);
      setSchemaError(null);
      return;
    }
    let cancelled = false;
    setSchemaLoading(true);
    setSchemaError(null);
    getVaultDataTable(table)
      .then((tb) => { if (!cancelled) setTableSchema(tb); })
      .catch((e) => { if (!cancelled) setSchemaError(errorMessage(e)); })
      .finally(() => { if (!cancelled) setSchemaLoading(false); });
    return () => { cancelled = true; };
  }, [kind, table]);

  // Cópia sem `required`: campo em branco significa "perguntar ao executar".
  const prefillFields: FieldSchema[] = useMemo(() => {
    if (!tableSchema) return [];
    return tableSchema.schema.fields
      .filter((f) => f.kind !== "formula" && f.kind !== "rollup")
      .map((f) => ({ ...f, required: false }));
  }, [tableSchema]);

  async function handleSubmit() {
    if (!canSubmit) return;
    setSaving(true);
    try {
      const compactPrefill = kind === "form" ? compact(prefill) : undefined;
      const op: DashboardOperation = {
        id: `op_${id}`,
        label: label.trim(),
        kind,
        prompt: kind === "chat" ? prompt.trim() : "",
        ...(kind === "form" ? { table } : {}),
        ...(compactPrefill && Object.keys(compactPrefill).length > 0 ? { prefill: compactPrefill } : {}),
        ...(preview && kind === "chat" ? { preview: true } : {}),
      };
      await onSubmit(op);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open
      wide
      title={t("apps.addOp.title")}
      onClose={onCancel}
      actions={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={saving}>{t("common.cancel")}</Button>
          <Button variant="primary" onClick={() => void handleSubmit()} disabled={!canSubmit} loading={saving}>
            {t("apps.addOp.submit")}
          </Button>
        </>
      }
    >
      <div className="ad-form">
        <Input label={t("apps.addOp.name")} value={label} onChange={(e) => setLabel(e.target.value)} placeholder={t("apps.addOp.namePh")} autoFocus />

        <div className="field">
          <label>{t("apps.addOp.type")}</label>
          <select className="input" value={kind} onChange={(e) => setKind(e.target.value as OperationKind)}>
            <option value="chat">{t("apps.addOp.typeChat")}</option>
            <option value="form">{t("apps.addOp.typeForm")}</option>
          </select>
        </div>

        {kind === "form" && (
          <div className="field">
            <label>{t("apps.addOp.target")}</label>
            <select className="input" value={table} onChange={(e) => setTable(e.target.value)}>
              {tables.length === 0 && <option value="">{t("apps.addOp.noTables")}</option>}
              {tables.map((tb) => (
                <option key={tb.path} value={tb.path}>{tb.title} ({tb.path})</option>
              ))}
            </select>
          </div>
        )}

        {kind === "chat" && (
          <>
            <Textarea
              label={t("apps.addOp.prompt")}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder={t("apps.addOp.promptPh", { field: `{${t("apps.addOp.promptPhField")}}` })}
              rows={3}
            />
            <label className="ad-check">
              <input type="checkbox" checked={preview} onChange={(e) => setPreview(e.target.checked)} />
              <span>
                <strong>{t("apps.addOp.planFirst")}</strong> {t("apps.addOp.planFirstDesc")}
              </span>
            </label>
          </>
        )}

        {kind === "form" && (
          <div className="ad-prefill">
            <div className="ad-eyebrow">{t("apps.addOp.prefill")}</div>
            <p className="ad-hint">
              {t("apps.addOp.prefillHint")}
            </p>
            {schemaLoading && <div className="ad-hint">{t("apps.refSearch.loadingTable")}</div>}
            {schemaError && <div className="ad-error">{schemaError}</div>}
            {!schemaLoading && !schemaError && prefillFields.length > 0 && (
              <FormRenderer
                key={table}
                fields={prefillFields}
                initialValues={prefill}
                hostPath={table}
                hideActions
                onChange={setPrefill}
                onSubmit={setPrefill}
              />
            )}
          </div>
        )}
      </div>
    </Dialog>
  );
}
