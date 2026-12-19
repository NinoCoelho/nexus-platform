// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useT } from "../../../i18n";
import "../../../styles/editor.css";

/** Navegador de JSON: objetos e listas recolhíveis (o primeiro nível abre aberto). */
export function JsonTree({ value, depth = 0, name }: { value: unknown; depth?: number; name?: string }) {
  const { t } = useT();
  const label = name !== undefined ? <span className="jt-key">{name}: </span> : null;
  if (value === null || typeof value !== "object") {
    const text = typeof value === "string" ? value : String(value);
    const long = text.length > 400;
    return (
      <div className="jt-row">{label}
        <span className={`jt-${value === null ? "null" : typeof value}`} title={long ? text : undefined}>
          {typeof value === "string" ? `"${long ? `${text.slice(0, 400)}…` : text}"` : text}</span>
      </div>
    );
  }
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value as Record<string, unknown>);
  const open = Array.isArray(value) ? "[" : "{";
  const close = Array.isArray(value) ? "]" : "}";
  if (entries.length === 0) return <div className="jt-row">{label}<span className="jt-null">{open}{close}</span></div>;
  return (
    <details className="jt-node" open={depth < 1}>
      <summary>{label}<span className="jt-sum">{open} {t("workflows.ed.json.items", { n: entries.length })} {close}</span></summary>
      <div className="jt-children">{entries.map(([k, v]) => <JsonTree key={k} name={k} value={v} depth={depth + 1} />)}</div>
    </details>
  );
}
