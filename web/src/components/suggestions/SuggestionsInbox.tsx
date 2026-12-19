// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { Button } from "../Button";
import { ConfirmDialog, toast } from "../ui";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { call, errMsg } from "../mind/http";
import { useT } from "../../i18n";
import "../../styles/brain.css";

export interface Suggestion { name: string; filename: string; description: string; content: string }

/** Contagem de sugestões pendentes (badge do menu). Falha silenciosa: é só um indicador. */
export function useSuggestionCount(active: boolean, refreshKey: unknown): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!active) return;
    let alive = true;
    const tick = () => call<{ suggestions: Suggestion[] }>("GET", "/dream/suggestions")
      .then((r) => { if (alive) setN(r.suggestions.length); }).catch(() => undefined);
    tick();
    const id = setInterval(tick, 60_000);
    return () => { alive = false; clearInterval(id); };
  }, [active, refreshKey]);
  return n;
}

/** Caixa de Sugestões: propostas do agente que dependem de você. Não é memória. */
export default function SuggestionsInbox() {
  const { t } = useT();
  const [items, setItems] = useState<Suggestion[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [dismiss, setDismiss] = useState<Suggestion | null>(null);
  const [dreaming, setDreaming] = useState(false);

  async function dreamDeep() {
    setDreaming(true);
    try {
      const r = await call<{ error: string | null }>("POST", "/dream/trigger?depth=deep");
      if (r.error) toast(r.error, "error"); else toast(t("mind.dream.done"), "success");
      load();
    } catch (e) { toast(errMsg(e), "error"); }
    finally { setDreaming(false); }
  }

  const load = useCallback(() => {
    call<{ suggestions: Suggestion[] }>("GET", "/dream/suggestions")
      .then((r) => setItems(r.suggestions))
      .catch((e) => { setItems([]); toast(errMsg(e), "error"); });
  }, []);
  useEffect(load, [load]);

  async function accept(s: Suggestion) {
    try {
      const r = await call<{ skill_name: string }>("POST", `/dream/suggestions/${encodeURIComponent(s.filename)}/accept`);
      toast(t("mind.dream.skillCreated", { name: r.skill_name }), "success");
      load();
    } catch (e) { toast(errMsg(e), "error"); }
  }

  if (items === null) return <p className="ax-note ax-loading">{t("mind.loading")}</p>;
  return (
    <div className="mente-scroll">
      <div className="bn-page">
        <header className="bn-hero">
          <h2>{t("sugg.title")}</h2>
          <p>{t("sugg.subtitle")}</p>
        </header>
        {items.length === 0 ? (
          <div className="bn-card">
            <p className="bn-preview" style={{ WebkitLineClamp: "unset" }}>{t("sugg.empty")}</p>
            <p className="bn-preview" style={{ WebkitLineClamp: "unset" }}>{t("sugg.how")}</p>
            <Button variant="primary" size="compact" loading={dreaming} onClick={() => void dreamDeep()}>{t("sugg.dreamDeep")}</Button>
          </div>
        ) : (
          <ul className="bn-list">
            {items.map((s) => (
              <li key={s.filename} className="bn-card">
                <div className="bn-top">
                  <span className="bn-badge">{t("sugg.kind.skill")}</span>
                  <h4 className="bn-title">{s.name}</h4>
                </div>
                {s.description && <p className="bn-preview">{s.description}</p>}
                {open === s.filename && <RichMarkdown text={s.content} />}
                <div className="bn-foot">
                  <Button variant="ghost" size="compact" onClick={() => setOpen(open === s.filename ? null : s.filename)}>
                    {t(open === s.filename ? "sugg.hide" : "sugg.review")}
                  </Button>
                  <span className="bn-actions" style={{ opacity: 1 }}>
                    <Button variant="primary" size="compact" onClick={() => void accept(s)}>{t("mind.dream.accept")}</Button>
                    <Button variant="ghost" size="compact" onClick={() => setDismiss(s)}>{t("mind.dream.dismiss")}</Button>
                  </span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ConfirmDialog
        open={!!dismiss}
        title={t("mind.dream.dismissTitle")}
        message={t("mind.dream.dismissMessage", { name: dismiss?.name ?? "" })}
        confirmLabel={t("mind.dream.dismiss")}
        destructive
        onConfirm={async () => {
          const s = dismiss; setDismiss(null);
          if (!s) return;
          try { await call("DELETE", `/dream/suggestions/${encodeURIComponent(s.filename)}`); load(); }
          catch (e) { toast(errMsg(e), "error"); }
        }}
        onClose={() => setDismiss(null)}
      />
    </div>
  );
}
