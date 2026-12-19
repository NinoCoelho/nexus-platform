// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Lançamento rápido mestre-detalhe: depois de salvar a linha-pai, cada tabela
 * filha (que tem uma ref apontando para a pai) ganha um formulário em linha
 * para adicionar itens já ligados à linha criada.
 */
import { useCallback, useEffect, useState } from "react";
import { addVaultDataTableRow } from "../api/datatable";
import type { FieldSchema } from "../types/form";
import RefCombobox from "../form/Combobox";
import { deriveLabelInfo, fetchTableCached, resolveRefPath, suggestNextPk, summarizeRow } from "../fields/refOptions";
import { Button } from "../../Button";
import { useT, errorMessage } from "../../../i18n";
import { toast } from "../../ui";

/** Rótulos legíveis das refs (`campo::id` → texto) para a mini-tabela. */
function useResolvedLabels(fields: FieldSchema[], hostPath: string) {
  const [lookup, setLookup] = useState<Map<string, string>>(new Map());
  const refFields = fields.filter((f) => f.kind === "ref" && f.target_table);
  useEffect(() => {
    if (refFields.length === 0) return;
    let cancelled = false;
    void (async () => {
      const targets = new Map<string, { pkName: string; labelField: FieldSchema | null; rows: Record<string, unknown>[] }>();
      for (const f of refFields) {
        const abs = resolveRefPath(hostPath, f.target_table!);
        if (targets.has(abs)) continue;
        try {
          const tbl = await fetchTableCached(abs);
          const info = deriveLabelInfo(tbl.schema.fields, tbl.schema.table);
          targets.set(abs, { pkName: info.pkName, labelField: info.labelField, rows: tbl.rows });
        } catch { /* ignora tabela ilegível */ }
      }
      if (cancelled) return;
      const next = new Map<string, string>();
      for (const f of refFields) {
        const t = targets.get(resolveRefPath(hostPath, f.target_table!));
        if (!t) continue;
        for (const r of t.rows) {
          const id = String(r[t.pkName] ?? r._id ?? "");
          if (id) next.set(`${f.name}::${id}`, summarizeRow(r, t.pkName, t.labelField));
        }
      }
      setLookup(next);
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hostPath, refFields.length]);
  return lookup;
}

interface Props {
  childPath: string;
  fields: FieldSchema[];
  fkField: string;
  parentPk: string;
  disabled: boolean;
  existingRows: Record<string, unknown>[];
  onAdded: () => void;
}

export default function QuickAddChildForm({ childPath, fields, fkField, parentPk, disabled, existingRows, onAdded }: Props) {
  const { t } = useT();
  const [busy, setBusy] = useState(false);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [addedRows, setAddedRows] = useState<Record<string, unknown>[]>([]);
  const visibleFields = fields.filter((f) => f.name !== fkField);
  const displayFields = visibleFields.filter((f) => f.kind !== "formula" && f.kind !== "rollup").slice(0, 5);
  const { pkName } = deriveLabelInfo(fields, null);
  const refLookup = useResolvedLabels(fields, childPath);

  const resetForm = useCallback(() => {
    const suggested = suggestNextPk([...existingRows, ...addedRows], pkName);
    setValues(suggested ? { [pkName]: suggested } : {});
  }, [existingRows, addedRows, pkName]);

  useEffect(() => { resetForm(); }, [addedRows]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSubmit = useCallback(async () => {
    setBusy(true);
    try {
      const row = { ...values, [fkField]: parentPk };
      await addVaultDataTableRow(childPath, row);
      toast(t("apps.quickAdd.added"), "success");
      setAddedRows((prev) => [...prev, row]);
      onAdded();
    } catch (e) {
      toast(t("apps.quickAdd.failed", { error: errorMessage(e) }), "error");
    } finally {
      setBusy(false);
    }
  }, [childPath, fkField, parentPk, values, onAdded]);

  if (disabled) return <p className="ad-hint">{t("apps.quickAdd.saveFirst")}</p>;

  const renderCell = (val: unknown, f: FieldSchema) => {
    if (val == null || val === "") return "—";
    if (f.kind === "ref") return refLookup.get(`${f.name}::${val}`) ?? String(val);
    return String(val);
  };

  return (
    <div className="ad-child">
      {addedRows.length > 0 && (
        <table className="ad-mini-table">
          <thead>
            <tr>
              {displayFields.map((f) => <th key={f.name}>{f.label ?? f.name}</th>)}
              <th />
            </tr>
          </thead>
          <tbody>
            {addedRows.map((r, i) => (
              <tr key={i}>
                {displayFields.map((f) => <td key={f.name}>{renderCell(r[f.name], f)}</td>)}
                <td>
                  <button className="ad-icon-btn" onClick={() => setAddedRows((prev) => prev.filter((_, j) => j !== i))} title={t("apps.quickAdd.removeFromList")} aria-label={t("apps.quickAdd.removeFromList")}>×</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="ad-inline-form">
        {visibleFields.map((f) => (
          <div key={f.name} className="ad-inline-field">
            <label>{f.label ?? f.name}{f.required && " *"}</label>
            {f.kind === "ref" ? (
              <RefCombobox
                field={f}
                hostPath={childPath}
                value={values[f.name] ?? ""}
                onChange={(v) => setValues((prev) => ({ ...prev, [f.name]: v }))}
                className="input"
              />
            ) : (
              <input
                className="input"
                type={f.kind === "number" ? "number" : f.kind === "date" ? "date" : "text"}
                placeholder={f.placeholder ?? ""}
                value={String(values[f.name] ?? "")}
                onChange={(e) => {
                  const v = f.kind === "number" && e.target.value !== "" ? parseFloat(e.target.value) : e.target.value;
                  setValues((prev) => ({ ...prev, [f.name]: v }));
                }}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void handleSubmit(); } }}
              />
            )}
          </div>
        ))}
        <Button variant="secondary" size="compact" onClick={() => void handleSubmit()} loading={busy}>
          {t("apps.quickAdd.addRow")}
        </Button>
      </div>
    </div>
  );
}
