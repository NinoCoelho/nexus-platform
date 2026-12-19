// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Gaveta de detalhe da skill: SKILL.md renderizado, metadados, segredos
// necessários (cruzados com as credenciais do usuário) e estado ligado/desligado.

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Download, Pencil, Send, Trash2, X } from "lucide-react";

import { Button } from "../Button";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { useT, t as tr } from "../../i18n";
import { catalogApi } from "./catalogApi";
import { errText, exportSkillFile, skillsApi, type SkillDetail } from "./api";

/** Rótulos de origem. Getters: resolvem o idioma no momento do uso (não no import). */
export const TRUST_LABEL: Record<string, string> = {
  get builtin() { return tr("skills.trust.builtin"); },
  get user() { return tr("skills.trust.user"); },
  get agent() { return tr("skills.trust.agent"); },
};

type Props = {
  name: string;
  enabled: boolean;
  togglable: boolean;
  /** Muda ao salvar/editar — força recarregar o detalhe. */
  rev: number;
  onToggle: (enabled: boolean) => void;
  onEdit: (d: SkillDetail) => void;
  onDeleted: (name: string) => void;
  onClose: () => void;
};

export function SkillDrawer({ name, enabled, togglable, rev, onToggle, onEdit, onDeleted, onClose }: Props) {
  const { t } = useT();
  const [detail, setDetail] = useState<SkillDetail | null>(null);
  const [have, setHave] = useState<Set<string> | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [confirm, setConfirm] = useState(false);

  useEffect(() => {
    let stop = false;
    setDetail(null);
    setErr("");
    skillsApi.get(name).then((d) => { if (!stop) setDetail(d); }).catch((e) => { if (!stop) setErr(errText(e)); });
    skillsApi.credentials().then((c) => { if (!stop) setHave(new Set(c.map((x) => x.name))); }).catch(() => { if (!stop) setHave(null); });
    return () => { stop = true; };
  }, [name, rev]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !confirm) onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose, confirm]);

  async function publish(skill: string) {
    setErr("");
    setInfo("");
    try {
      const r = await catalogApi.publish(skill);
      setInfo(t("skills.catalog.published", { name: r.name, version: r.version }));
    } catch (e) {
      setErr(errText(e));
    }
  }

  async function remove() {
    setConfirm(false);
    try {
      await skillsApi.remove(name);
      onDeleted(name);
    } catch (e) {
      setErr(errText(e));
    }
  }

  return createPortal(
    <>
      <div className="sk-scrim" onClick={onClose} />
      <aside className="sk-drawer" role="dialog" aria-label={t("skills.drawer.aria", { name })}>
        <header className="sk-drawer-head">
          <h3 className="mono">{name}</h3>
          <button type="button" className="icon-btn" aria-label={t("skills.common.close")} onClick={onClose}><X size={16} /></button>
        </header>
        <div className="sk-drawer-body">
          {err && <div className="banner">{err}</div>}
          {info && <p className="sk-muted" role="status">{info}</p>}
          {!detail && !err && <p className="sk-muted">{t("skills.common.loading")}</p>}
          {detail && (
            <>
              <p className="sk-desc">{detail.description}</p>
              <dl className="sk-meta">
                <dt>{t("skills.drawer.origin")}</dt>
                <dd>{TRUST_LABEL[detail.trust] ?? detail.trust}</dd>
                <dt>{t("skills.drawer.state")}</dt>
                <dd className="sk-state-row">
                  {enabled ? t("skills.drawer.on") : t("skills.drawer.off")}
                  {togglable ? (
                    <button type="button" role="switch" aria-checked={enabled} aria-label={t("skills.drawer.aria", { name })} className="switch" onClick={() => onToggle(!enabled)}>
                      <span className="switch-thumb" />
                    </button>
                  ) : (
                    <span className="sk-muted">{t("skills.drawer.alwaysOn")}</span>
                  )}
                </dd>
                {detail.tags.length > 0 && (
                  <>
                    <dt>{t("skills.drawer.tags")}</dt>
                    <dd className="sk-chips">{detail.tags.map((tag) => <span key={tag} className="sk-chip">{tag}</span>)}</dd>
                  </>
                )}
                <dt>{t("skills.drawer.secrets")}</dt>
                <dd>
                  {detail.requires_keys.length === 0 && <span className="sk-muted">{t("skills.common.none")}</span>}
                  <ul className="sk-keys">
                    {detail.requires_keys.map((k) => {
                      const ok = have?.has(k.name);
                      return (
                        <li key={k.name}>
                          <span className="mono">{k.name}</span>
                          {have && <span className={`sk-badge ${ok ? "ok" : "miss"}`}>{ok ? t("skills.drawer.keyFound") : t("skills.drawer.keyMissing")}</span>}
                          {k.help && <span className="sk-muted"> — {k.help}</span>}
                          {k.url && !ok && <> <a href={k.url} target="_blank" rel="noreferrer noopener">{t("skills.drawer.getKey")}</a></>}
                        </li>
                      );
                    })}
                  </ul>
                  {detail.requires_keys.some((k) => have && !have.has(k.name)) && (
                    <p className="sk-muted">{t("skills.drawer.registerHint")}</p>
                  )}
                </dd>
                {detail.derived_from?.wizard_ask && (
                  <>
                    <dt>{t("skills.drawer.createdBy")}</dt>
                    <dd>“{detail.derived_from.wizard_ask}”{detail.derived_from.sources.length > 0 && ` · ${t("skills.drawer.sources", { n: detail.derived_from.sources.length })}`}</dd>
                  </>
                )}
              </dl>
              <div className="sk-actions">
                <Button size="compact" onClick={() => onEdit(detail)}><Pencil size={13} /> {t("skills.drawer.edit")}</Button>
                {detail.trust !== "builtin" && (
                  <Button size="compact" onClick={() => void publish(detail.name)}><Send size={13} /> {t("skills.catalog.publish")}</Button>
                )}
                <Button size="compact" onClick={() => exportSkillFile(detail.name, detail.raw)}><Download size={13} /> {t("skills.drawer.export")}</Button>
                {confirm ? (
                  <>
                    <span className="sk-muted">{t("skills.drawer.confirmAsk")}</span>
                    <Button size="compact" variant="destructive" onClick={() => void remove()}>{t("skills.drawer.confirmDelete")}</Button>
                    <Button size="compact" variant="ghost" onClick={() => setConfirm(false)}>{t("skills.common.cancel")}</Button>
                  </>
                ) : (
                  <Button size="compact" variant="destructive" onClick={() => setConfirm(true)}><Trash2 size={13} /> {t("skills.drawer.delete")}</Button>
                )}
              </div>
              <div className="sk-md"><RichMarkdown text={detail.body} /></div>
            </>
          )}
        </div>
      </aside>
    </>,
    document.body,
  );
}
