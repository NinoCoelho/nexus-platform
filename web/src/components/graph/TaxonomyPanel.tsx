// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { Button } from "../Button";
import { errMsg } from "../mind/http";
import { graphApi, type TaxNode, type TaxSuggestion } from "./api";
import { typeColor } from "./colors";
import { useT } from "../../i18n";

function Row({ n, depth, root, active, onPick }: { n: TaxNode; depth: number; root: string; active: string | null; onPick: (t: string) => void }) {
  return (
    <>
      <button className={`gv-row ${active === n.type ? "active" : ""}`} style={{ paddingLeft: 8 + depth * 14 }} onClick={() => onPick(n.type)}>
        <i className="gv-dot" style={{ background: typeColor(root) }} />
        <span className="gv-row-name">{n.type}</span>
        <span className="gv-row-n">{n.total}</span>
      </button>
      {n.children.map((c) => <Row key={c.type} n={c} depth={depth + 1} root={root} active={active} onPick={onPick} />)}
    </>
  );
}

/** Árvore de tipos (IS_A) + sugestões de tipos novos vindos do que a extração realmente produziu. */
export default function TaxonomyPanel({
  activeType, onPickType, onChanged,
}: { activeType: string | null; onPickType: (t: string | null) => void; onChanged: () => void }) {
  const { t } = useT();
  const [tree, setTree] = useState<TaxNode[]>([]);
  const [orphans, setOrphans] = useState(0);
  const [sugg, setSugg] = useState<TaxSuggestion[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    graphApi.taxonomy().then((r) => { setTree(r.tree); setOrphans(r.orphans); }).catch((e) => setError(errMsg(e)));
  }, []);
  useEffect(load, [load]);

  const suggest = async () => {
    setBusy(true); setError("");
    try { setSugg((await graphApi.suggest()).suggestions); }
    catch (e) { setError(errMsg(e)); }
    finally { setBusy(false); }
  };
  const accept = async (s: TaxSuggestion) => {
    setBusy(true); setError("");
    try {
      const r = await graphApi.applyTaxonomy([{ type: s.type, parent: s.parent }]);
      if (r.errors.length) setError(r.errors[0].error);
      setSugg((cur) => (cur ?? []).filter((x) => x.type !== s.type));
      load(); onChanged();
    } catch (e) { setError(errMsg(e)); }
    finally { setBusy(false); }
  };

  if (tree.length === 0 && !error) return null;
  return (
    <details className="gv-tax">
      <summary>{t("mind.tax.title")}{orphans > 0 && <span className="gv-tax-badge">{orphans}</span>}</summary>
      {error && <p className="banner gv-banner" role="alert">{error}</p>}
      <div className="gv-tax-tree">
        {tree.map((n) => <Row key={n.type} n={n} depth={0} root={n.type} active={activeType} onPick={(ty) => onPickType(activeType === ty ? null : ty)} />)}
      </div>
      <Button size="compact" disabled={busy} onClick={() => void suggest()}>{t("mind.tax.suggest")}</Button>
      {sugg && sugg.length === 0 && <p className="gv-muted">{t("mind.tax.none")}</p>}
      {sugg?.map((s) => (
        <div key={s.type} className="gv-sugg">
          <div><strong>{s.type}</strong> <span className="gv-muted">· {s.count}</span></div>
          <div className="gv-muted">{s.parent ? t("mind.tax.isA", { parent: s.parent }) : t("mind.tax.newRoot")}</div>
          <Button size="compact" variant="primary" disabled={busy} onClick={() => void accept(s)}>{t("mind.tax.accept")}</Button>
          <Button size="compact" variant="ghost" onClick={() => setSugg((cur) => (cur ?? []).filter((x) => x.type !== s.type))}>{t("mind.tax.dismiss")}</Button>
        </div>
      ))}
    </details>
  );
}
