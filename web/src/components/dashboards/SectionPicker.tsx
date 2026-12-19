// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { useT } from "../../i18n";
import { dashboards } from "./api";
import type { OutlineSection } from "./slidesModel";

/** Seletor de trecho de um .md: carrega o md-outline do arquivo. `whole` = oferece "Documento inteiro". */
export default function SectionPicker({ id, path, value, onChange, whole = true }: {
  id: string;
  path: string;
  value: string;
  onChange: (ref: string) => void;
  whole?: boolean;
}) {
  const { t } = useT();
  const [items, setItems] = useState<OutlineSection[] | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!path) { setItems(null); setErr(""); return; }
    let off = false;
    setItems(null); setErr("");
    dashboards.mdOutline(path)
      .then((l) => { if (!off) { setItems(l); if (!whole && !value && l[0]) onChange(l[0].ref); } })
      .catch((e) => { if (!off) { setItems([]); setErr((e as Error).message); } });
    return () => { off = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  const minLevel = items?.length ? Math.min(...items.map((s) => s.level)) : 1;
  return (
    <>
      <select id={id} className="input" value={value} disabled={!path || items === null}
        onChange={(e) => onChange(e.target.value)}>
        {whole && <option value="">{t("dashboards.section.whole")}</option>}
        {(items ?? []).map((s) => (
          <option key={s.ref} value={s.ref}>
            {"\u00A0\u00A0".repeat(s.level - minLevel)}{s.title}
          </option>
        ))}
        {value && items && !items.some((s) => s.ref === value) && <option value={value}>{value}</option>}
      </select>
      {items !== null && !err && items.length === 0 && <span className="help">{t("dashboards.section.none")}</span>}
      {err && <span className="de-err" role="alert">{err}</span>}
    </>
  );
}
