// Gaveta de detalhe da skill: SKILL.md renderizado, metadados, segredos
// necessários (cruzados com as credenciais do usuário) e estado ligado/desligado.

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Download, Pencil, Trash2, X } from "lucide-react";

import { Button } from "../Button";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { errText, exportSkillFile, skillsApi, type SkillDetail } from "./api";

export const TRUST_LABEL: Record<string, string> = {
  builtin: "embutida",
  user: "sua",
  agent: "do agente",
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
  const [detail, setDetail] = useState<SkillDetail | null>(null);
  const [have, setHave] = useState<Set<string> | null>(null);
  const [err, setErr] = useState("");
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
      <aside className="sk-drawer" role="dialog" aria-label={`Skill ${name}`}>
        <header className="sk-drawer-head">
          <h3 className="mono">{name}</h3>
          <button type="button" className="icon-btn" aria-label="Fechar" onClick={onClose}><X size={16} /></button>
        </header>
        <div className="sk-drawer-body">
          {err && <div className="banner">{err}</div>}
          {!detail && !err && <p className="sk-muted">Carregando…</p>}
          {detail && (
            <>
              <p className="sk-desc">{detail.description}</p>
              <dl className="sk-meta">
                <dt>Origem</dt>
                <dd>{TRUST_LABEL[detail.trust] ?? detail.trust}</dd>
                <dt>Estado</dt>
                <dd className="sk-state-row">
                  {enabled ? "ligada" : "desligada"}
                  {togglable ? (
                    <button type="button" role="switch" aria-checked={enabled} aria-label={`Skill ${name}`} className="switch" onClick={() => onToggle(!enabled)}>
                      <span className="switch-thumb" />
                    </button>
                  ) : (
                    <span className="sk-muted">(sempre disponível ao agente)</span>
                  )}
                </dd>
                {detail.tags.length > 0 && (
                  <>
                    <dt>Tags</dt>
                    <dd className="sk-chips">{detail.tags.map((t) => <span key={t} className="sk-chip">{t}</span>)}</dd>
                  </>
                )}
                <dt>Segredos</dt>
                <dd>
                  {detail.requires_keys.length === 0 && <span className="sk-muted">nenhum</span>}
                  <ul className="sk-keys">
                    {detail.requires_keys.map((k) => {
                      const ok = have?.has(k.name);
                      return (
                        <li key={k.name}>
                          <span className="mono">{k.name}</span>
                          {have && <span className={`sk-badge ${ok ? "ok" : "miss"}`}>{ok ? "credencial encontrada" : "falta cadastrar"}</span>}
                          {k.help && <span className="sk-muted"> — {k.help}</span>}
                          {k.url && !ok && <> <a href={k.url} target="_blank" rel="noreferrer noopener">obter chave</a></>}
                        </li>
                      );
                    })}
                  </ul>
                  {detail.requires_keys.some((k) => have && !have.has(k.name)) && (
                    <p className="sk-muted">Cadastre em Configurações → Credenciais com o mesmo nome.</p>
                  )}
                </dd>
                {detail.derived_from?.wizard_ask && (
                  <>
                    <dt>Criada por</dt>
                    <dd>“{detail.derived_from.wizard_ask}”{detail.derived_from.sources.length > 0 && ` · ${detail.derived_from.sources.length} fonte(s)`}</dd>
                  </>
                )}
              </dl>
              <div className="sk-actions">
                <Button size="compact" onClick={() => onEdit(detail)}><Pencil size={13} /> Editar</Button>
                <Button size="compact" onClick={() => exportSkillFile(detail.name, detail.raw)}><Download size={13} /> Exportar</Button>
                {confirm ? (
                  <>
                    <span className="sk-muted">Remover a pasta da skill do disco?</span>
                    <Button size="compact" variant="destructive" onClick={() => void remove()}>Confirmar exclusão</Button>
                    <Button size="compact" variant="ghost" onClick={() => setConfirm(false)}>Cancelar</Button>
                  </>
                ) : (
                  <Button size="compact" variant="destructive" onClick={() => setConfirm(true)}><Trash2 size={13} /> Excluir</Button>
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
