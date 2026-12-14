// Editor de skill: formulário (frontmatter + corpo) ou SKILL.md cru.

import { useState } from "react";
import { X } from "lucide-react";

import { Button } from "../Button";
import { Input, Textarea } from "../Input";
import { Dialog } from "../ui";
import { skillsApi, errText } from "./api";
import { NAME_RE, composeSkill, parseSkill, type SkillForm } from "./frontmatter";
import { SecretPicker } from "./SecretPicker";

type Props = {
  /** Existente: edita (nome fixo). Ausente: cria a partir de `initial`. */
  editing?: { name: string; raw: string };
  initial?: SkillForm;
  onClose: () => void;
  onSaved: (name: string) => void;
};

const EMPTY: SkillForm = { name: "", description: "", tags: [], keys: [], extra: "", body: "" };

export function SkillEditor({ editing, initial, onClose, onSaved }: Props) {
  const parsed = editing ? parseSkill(editing.raw) : null;
  const [form, setForm] = useState<SkillForm>(parsed ?? initial ?? EMPTY);
  const [raw, setRaw] = useState(editing?.raw ?? "");
  const [mode, setMode] = useState<"form" | "raw">(editing && !parsed ? "raw" : "form");
  const [tagText, setTagText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const set = (patch: Partial<SkillForm>) => setForm((f) => ({ ...f, ...patch }));

  function switchTo(next: "form" | "raw") {
    if (next === mode) return;
    setErr("");
    if (next === "raw") {
      setRaw(composeSkill(form));
    } else {
      const p = parseSkill(raw);
      if (!p) { setErr("Frontmatter fora do padrão do formulário — edite no modo SKILL.md."); return; }
      setForm(p);
    }
    setMode(next);
  }

  function addTag() {
    const t = tagText.trim().replace(/,$/, "");
    if (t && !form.tags.includes(t)) set({ tags: [...form.tags, t] });
    setTagText("");
  }

  async function save() {
    setErr("");
    let name = editing?.name ?? form.name.trim();
    let content: string;
    if (mode === "raw") {
      content = raw;
      const p = parseSkill(raw);
      if (!editing) {
        if (!p) { setErr("Informe name e description simples no frontmatter."); return; }
        name = p.name;
      }
    } else {
      if (!form.description.trim()) { setErr("A descrição é obrigatória."); return; }
      content = composeSkill({ ...form, name });
    }
    if (!NAME_RE.test(name)) {
      setErr("Nome inválido: minúsculas, números e hífens, começando por letra (até 64).");
      return;
    }
    setBusy(true);
    try {
      if (editing) await skillsApi.update(name, content);
      else await skillsApi.create(name, content);
      onSaved(name);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open
      wide
      title={editing ? `Editar skill — ${editing.name}` : "Nova skill"}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>Salvar</Button>
        </>
      }
    >
      <div className="sk-form">
        <div className="sk-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={mode === "form"} className={`sk-tab ${mode === "form" ? "on" : ""}`} onClick={() => switchTo("form")}>Formulário</button>
          <button type="button" role="tab" aria-selected={mode === "raw"} className={`sk-tab ${mode === "raw" ? "on" : ""}`} onClick={() => switchTo("raw")}>SKILL.md</button>
        </div>
        {err && <div className="banner" role="alert">{err}</div>}

        {mode === "raw" ? (
          <Textarea
            aria-label="Conteúdo do SKILL.md"
            className="sk-raw mono"
            rows={22}
            spellCheck={false}
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
          />
        ) : (
          <>
            <div className="sk-grid">
              <Input label="Nome" value={form.name} disabled={!!editing} placeholder="minha-skill" onChange={(e) => set({ name: e.target.value })} />
              <Input label="Descrição" value={form.description} placeholder="Quando o agente deve usar esta skill" onChange={(e) => set({ description: e.target.value })} />
            </div>

            <div className="sk-field">
              <span className="sk-label">Tags</span>
              <div className="sk-chips">
                {form.tags.map((t) => (
                  <span key={t} className="sk-chip">
                    {t}
                    <button type="button" aria-label={`Remover tag ${t}`} onClick={() => set({ tags: form.tags.filter((x) => x !== t) })}><X size={11} /></button>
                  </span>
                ))}
                <input
                  className="input sk-tag-input"
                  aria-label="Nova tag"
                  placeholder="adicionar tag…"
                  value={tagText}
                  onChange={(e) => setTagText(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addTag(); } }}
                  onBlur={addTag}
                />
              </div>
            </div>

            <div className="sk-field">
              <span className="sk-label">Segredos necessários</span>
              <div className="sk-chips">
                {form.keys.map((k) => (
                  <span key={k.name} className="sk-chip mono">
                    {k.name}
                    <button type="button" aria-label={`Remover segredo ${k.name}`} onClick={() => set({ keys: form.keys.filter((x) => x.name !== k.name) })}><X size={11} /></button>
                  </span>
                ))}
                {form.keys.length === 0 && <span className="sk-muted">nenhum</span>}
              </div>
              <SecretPicker taken={form.keys.map((k) => k.name)} onPick={(name) => set({ keys: [...form.keys, { name }] })} />
            </div>

            <Textarea
              label="Corpo (Markdown)"
              className="sk-body mono"
              rows={14}
              spellCheck={false}
              value={form.body}
              onChange={(e) => set({ body: e.target.value })}
            />
            {form.extra && (
              <details className="sk-extra">
                <summary>Frontmatter adicional preservado</summary>
                <pre className="mono">{form.extra}</pre>
              </details>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}
