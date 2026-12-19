// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Editor de skill: formulário (frontmatter + corpo) ou SKILL.md cru.

import { useState } from "react";
import { X } from "lucide-react";

import { Button } from "../Button";
import { Input, Textarea } from "../Input";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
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
  const { t } = useT();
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
      if (!p) { setErr(t("skills.editor.errFrontmatter")); return; }
      setForm(p);
    }
    setMode(next);
  }

  function addTag() {
    const tag = tagText.trim().replace(/,$/, "");
    if (tag && !form.tags.includes(tag)) set({ tags: [...form.tags, tag] });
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
        if (!p) { setErr(t("skills.editor.errRawNeeds")); return; }
        name = p.name;
      }
    } else {
      if (!form.description.trim()) { setErr(t("skills.editor.errDescRequired")); return; }
      content = composeSkill({ ...form, name });
    }
    if (!NAME_RE.test(name)) {
      setErr(t("skills.editor.errName"));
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
      title={editing ? t("skills.editor.titleEdit", { name: editing.name }) : t("skills.editor.titleNew")}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("skills.common.cancel")}</Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>{t("skills.common.save")}</Button>
        </>
      }
    >
      <div className="sk-form">
        <div className="sk-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={mode === "form"} className={`sk-tab ${mode === "form" ? "on" : ""}`} onClick={() => switchTo("form")}>{t("skills.editor.tabForm")}</button>
          <button type="button" role="tab" aria-selected={mode === "raw"} className={`sk-tab ${mode === "raw" ? "on" : ""}`} onClick={() => switchTo("raw")}>SKILL.md</button>
        </div>
        {err && <div className="banner" role="alert">{err}</div>}

        {mode === "raw" ? (
          <Textarea
            aria-label={t("skills.editor.rawAria")}
            className="sk-raw mono"
            rows={22}
            spellCheck={false}
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
          />
        ) : (
          <>
            <div className="sk-grid">
              <Input label={t("skills.editor.name")} value={form.name} disabled={!!editing} placeholder="minha-skill" onChange={(e) => set({ name: e.target.value })} />
              <Input label={t("skills.editor.description")} value={form.description} placeholder={t("skills.editor.descriptionPh")} onChange={(e) => set({ description: e.target.value })} />
            </div>

            <div className="sk-field">
              <span className="sk-label">{t("skills.editor.tags")}</span>
              <div className="sk-chips">
                {form.tags.map((tag) => (
                  <span key={tag} className="sk-chip">
                    {tag}
                    <button type="button" aria-label={t("skills.editor.removeTag", { name: tag })} onClick={() => set({ tags: form.tags.filter((x) => x !== tag) })}><X size={11} /></button>
                  </span>
                ))}
                <input
                  className="input sk-tag-input"
                  aria-label={t("skills.editor.newTag")}
                  placeholder={t("skills.editor.addTagPh")}
                  value={tagText}
                  onChange={(e) => setTagText(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addTag(); } }}
                  onBlur={addTag}
                />
              </div>
            </div>

            <div className="sk-field">
              <span className="sk-label">{t("skills.editor.requiredSecrets")}</span>
              <div className="sk-chips">
                {form.keys.map((k) => (
                  <span key={k.name} className="sk-chip mono">
                    {k.name}
                    <button type="button" aria-label={t("skills.editor.removeSecret", { name: k.name })} onClick={() => set({ keys: form.keys.filter((x) => x.name !== k.name) })}><X size={11} /></button>
                  </span>
                ))}
                {form.keys.length === 0 && <span className="sk-muted">{t("skills.common.none")}</span>}
              </div>
              <SecretPicker taken={form.keys.map((k) => k.name)} onPick={(name) => set({ keys: [...form.keys, { name }] })} />
            </div>

            <Textarea
              label={t("skills.editor.body")}
              className="sk-body mono"
              rows={14}
              spellCheck={false}
              value={form.body}
              onChange={(e) => set({ body: e.target.value })}
            />
            {form.extra && (
              <details className="sk-extra">
                <summary>{t("skills.editor.extra")}</summary>
                <pre className="mono">{form.extra}</pre>
              </details>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}
