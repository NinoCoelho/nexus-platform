// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * FormRenderer — formulário dinâmico a partir de um array de FieldSchema.
 * Usado pelo diálogo de aprovação (kind='form') e pelo DataTableView
 * (adicionar/editar linha). Coleta os valores localmente, valida os campos
 * obrigatórios no envio e chama onSubmit com o dicionário final.
 */

import { FormEvent, useState } from "react";
import type { FieldSchema } from "../types/form";
import { Button } from "../../Button";
import RefCombobox from "./Combobox";
import { useT } from "../../../i18n";
import "./at-form.css";

interface Props {
  fields: FieldSchema[];
  initialValues?: Record<string, unknown>;
  onSubmit: (values: Record<string, unknown>) => void;
  /** Optional: fires after every field change with the latest values. */
  onChange?: (values: Record<string, unknown>) => void;
  onCancel?: () => void;
  submitLabel?: string;
  /** Vault path of the host file. Required for kind="ref" target_table resolution. */
  hostPath?: string;
  /** Hide the form-actions row (Cancel / Submit). The parent owns those. */
  hideActions?: boolean;
}

export default function FormRenderer({
  fields,
  initialValues = {},
  onSubmit,
  onChange,
  onCancel,
  submitLabel,
  hostPath = "",
  hideActions = false,
}: Props) {
  const { t } = useT();
  const [values, setValues] = useState<Record<string, unknown>>(() => {
    const init: Record<string, unknown> = {};
    for (const f of fields) {
      if (f.name in initialValues) {
        init[f.name] = initialValues[f.name];
      } else if (f.default !== undefined) {
        init[f.name] = f.default;
      } else if (f.kind === "boolean") {
        init[f.name] = false;
      } else if (f.kind === "multiselect") {
        init[f.name] = [];
      } else {
        init[f.name] = "";
      }
    }
    return init;
  });
  const [errors, setErrors] = useState<Record<string, string>>({});

  function set(name: string, value: unknown) {
    setValues((v) => {
      const next = { ...v, [name]: value };
      // Dispara onChange com o snapshot mais novo para quem precisa dos
      // valores ao vivo não ficar uma tecla atrasado.
      onChange?.(next);
      return next;
    });
    setErrors((e) => {
      const next = { ...e };
      delete next[name];
      return next;
    });
  }

  function validate(): boolean {
    const errs: Record<string, string> = {};
    for (const f of fields) {
      if (!f.required) continue;
      const val = values[f.name];
      if (
        val === undefined ||
        val === null ||
        val === "" ||
        (Array.isArray(val) && val.length === 0)
      ) {
        errs[f.name] = t("apps.form.required", { name: f.label ?? f.name });
      }
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!validate()) return;
    onSubmit(values);
  }

  return (
    <form className="at-form" onSubmit={handleSubmit}>
      {fields.map((f) => (
        <div key={f.name} className="at-form-field">
          <label className="at-form-label">
            {f.label ?? f.name}
            {f.required && <span className="at-form-required"> *</span>}
          </label>
          {(f.help || f.help_url) && (
            <p className="at-form-help">
              {f.help}
              {f.help_url && (
                <>
                  {f.help ? " " : ""}
                  <a href={f.help_url} target="_blank" rel="noreferrer">
                    {t("apps.form.getHere")}
                  </a>
                </>
              )}
            </p>
          )}
          <FieldInput field={f} value={values[f.name]} onChange={(v) => set(f.name, v)} hostPath={hostPath} />
          {errors[f.name] && <p className="at-form-error">{errors[f.name]}</p>}
        </div>
      ))}
      {!hideActions && (
        <div className="at-form-actions">
          {onCancel && (
            <Button type="button" variant="ghost" size="compact" onClick={onCancel}>
              {t("common.cancel")}
            </Button>
          )}
          <Button type="submit" variant="primary" size="compact">
            {submitLabel ?? t("apps.form.submit")}
          </Button>
        </div>
      )}
    </form>
  );
}

interface FieldInputProps {
  field: FieldSchema;
  value: unknown;
  onChange: (v: unknown) => void;
  hostPath?: string;
}

function FieldInput({ field, value, onChange, hostPath }: FieldInputProps) {
  const { t } = useT();
  const kind = field.kind ?? "text";

  if (kind === "ref") {
    return <RefCombobox field={field} hostPath={hostPath ?? ""} value={value} onChange={onChange} />;
  }

  // Campo secreto: sempre type=password, antes de qualquer ramo por kind.
  if (field.secret) {
    return (
      <input
        type="password"
        className="at-input"
        value={String(value ?? "")}
        placeholder={field.placeholder ?? ""}
        autoComplete="new-password"
        spellCheck={false}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  if (kind === "boolean") {
    return (
      <label className="at-check">
        <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
        <span>{field.placeholder ?? ""}</span>
      </label>
    );
  }

  if (kind === "select" && field.choices) {
    return (
      <select className="at-input" value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
        <option value="">{field.placeholder ?? t("apps.form.select")}</option>
        {field.choices.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    );
  }

  if (kind === "multiselect" && field.choices) {
    const selected = Array.isArray(value) ? (value as string[]) : [];
    return (
      <div className="at-multiselect">
        {field.choices.map((c) => (
          <label key={c} className="at-check">
            <input
              type="checkbox"
              checked={selected.includes(c)}
              onChange={(e) => {
                if (e.target.checked) onChange([...selected, c]);
                else onChange(selected.filter((s) => s !== c));
              }}
            />
            <span>{c}</span>
          </label>
        ))}
      </div>
    );
  }

  if (kind === "textarea") {
    return (
      <textarea
        className="at-input at-textarea"
        value={String(value ?? "")}
        placeholder={field.placeholder ?? ""}
        onChange={(e) => onChange(e.target.value)}
        rows={4}
      />
    );
  }

  if (kind === "number") {
    return (
      <input
        type="number"
        className="at-input"
        value={String(value ?? "")}
        placeholder={field.placeholder ?? ""}
        onChange={(e) => onChange(e.target.value === "" ? "" : parseFloat(e.target.value))}
      />
    );
  }

  if (kind === "date") {
    return (
      <input type="date" className="at-input" value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} />
    );
  }

  if (kind === "formula" || kind === "rollup") {
    return (
      <input
        type="text"
        className="at-input"
        value={String(value ?? "")}
        readOnly
        placeholder={
          field.formula ? `= ${field.formula}` :
          field.rollup_aggregate ? `${field.rollup_aggregate}(${field.rollup_source_field ?? ""})` :
          t("apps.form.computed")
        }
        title={t("apps.form.formulaTitle")}
      />
    );
  }

  if (kind === "vault-link") {
    return (
      <input
        type="text"
        className="at-input"
        value={String(value ?? "")}
        placeholder={field.placeholder ?? t("apps.form.vaultPathPh")}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  return (
    <input
      type="text"
      className="at-input"
      value={String(value ?? "")}
      placeholder={field.placeholder ?? ""}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}
