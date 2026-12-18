import { useEffect, useMemo, useState } from "react";
import { X } from "lucide-react";
import { getVaultTree, type VaultNode } from "../apps/api/vault";
import { errorMessage, useT } from "../../i18n";

const LIMIT = 80;

/** Seletor de caminhos do vault (árvore de `/vault/tree`, filtro por texto). Um ou vários arquivos, ou uma pasta. */
export default function VaultPicker({ value, onChange, kind = "file", multiple = false, label }: {
  value: string[];
  onChange: (v: string[]) => void;
  kind?: "file" | "dir";
  multiple?: boolean;
  label: string;
}) {
  const { t } = useT();
  const [nodes, setNodes] = useState<VaultNode[] | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    let off = false;
    getVaultTree().then((n) => { if (!off) setNodes(n); }).catch((e) => { if (!off) setErr(errorMessage(e)); });
    return () => { off = true; };
  }, []);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (nodes ?? [])
      .filter((n) => n.type === kind && (!needle || n.path.toLowerCase().includes(needle)))
      .slice(0, LIMIT);
  }, [nodes, q, kind]);

  const toggle = (p: string) => {
    if (!multiple) return onChange([p]);
    onChange(value.includes(p) ? value.filter((x) => x !== p) : [...value, p]);
  };

  return (
    <div className="de-picker">
      {value.length > 0 && (
        <ul className="de-chips" aria-label={label}>
          {value.map((p) => (
            <li key={p} className="de-chip">
              <code>{p}</code>
              <button type="button" onClick={() => onChange(value.filter((x) => x !== p))} aria-label={t("dashboards.picker.remove", { path: p })}><X size={11} /></button>
            </li>
          ))}
        </ul>
      )}
      <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("dashboards.picker.filter")} aria-label={label} />
      {err && <p className="de-err" role="alert">{err}</p>}
      <ul className="de-picker-list" role="listbox" aria-label={label} aria-multiselectable={multiple}>
        {nodes && shown.length === 0 && <li className="de-picker-empty">{t("dashboards.picker.empty")}</li>}
        {shown.map((n) => (
          <li key={n.path} role="option" aria-selected={value.includes(n.path)}>
            <button type="button" className={value.includes(n.path) ? "is-on" : ""} onClick={() => toggle(n.path)}>{n.path}</button>
          </li>
        ))}
      </ul>
    </div>
  );
}
