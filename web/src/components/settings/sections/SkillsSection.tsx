// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Seção "Skills" do diálogo de configurações.
//
// Busca o catálogo de skills por conta própria — a seção só monta quando
// fica ativa (effect de mount). Lista com busca/filtro por tag, gaveta de
// detalhe, editor, assistente de criação e importar/exportar.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Download, Plus, Sparkles, Upload } from "lucide-react";

import { useT } from "../../../i18n";
import { Button } from "../../Button";
import {
  errText,
  exportSkillsArchive,
  importSkillsArchive,
  skillsApi,
  type SkillDetail,
  type SkillItem,
} from "../../skills/api";
import { CatalogPanel } from "../../skills/CatalogPanel";
import { SkillDrawer, TRUST_LABEL } from "../../skills/SkillDrawer";
import { SkillEditor } from "../../skills/SkillEditor";
import { SkillWizard } from "../../skills/SkillWizard";
import { parseSkill, type SkillForm } from "../../skills/frontmatter";
import "../../skills/skills.css";

type EditorState =
  | null
  | { kind: "edit"; name: string; raw: string }
  | { kind: "new"; initial?: SkillForm };

export function SkillsSection() {
  const { t } = useT();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [rev, setRev] = useState(0);
  const [editor, setEditor] = useState<EditorState>(null);
  const [wizard, setWizard] = useState(false);
  const [catalog, setCatalog] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    try {
      setSkills(await skillsApi.list());
    } catch (e) {
      setError(errText(e));
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  async function toggleSkill(name: string, enabled: boolean) {
    try {
      await skillsApi.setEnabled(name, enabled);
      setSkills((prev) => prev.map((sk) => (sk.name === name ? { ...sk, enabled } : sk)));
    } catch (e) {
      setError(errText(e));
    }
  }

  async function onImport(file: File) {
    setError("");
    setNotice("");
    try {
      if (/\.md$/i.test(file.name)) {
        const raw = await file.text();
        const p = parseSkill(raw);
        if (!p) throw new Error(t("settings.skills.badFrontmatter"));
        await skillsApi.create(p.name, raw);
        setNotice(t("settings.skills.imported", { name: p.name }));
      } else {
        const r = await importSkillsArchive(file);
        const n = r.imported.length;
        setNotice(
          r.skipped.length
            ? t("settings.skills.importedSkipped", { n, skipped: r.skipped.map((s) => `${s.name} (${s.reason})`).join(", ") })
            : t("settings.skills.importedCount", { n }),
        );
      }
      await reload();
    } catch (e) {
      setError(errText(e));
    }
  }

  async function onExportAll() {
    try {
      await exportSkillsArchive();
    } catch (e) {
      setError(errText(e));
    }
  }

  function saved(name: string) {
    setEditor(null);
    setWizard(false);
    setOpen(name);
    setRev((r) => r + 1);
    void reload();
  }

  const allTags = useMemo(
    () => [...new Set(skills.flatMap((s) => s.tags ?? []))].sort((a, b) => a.localeCompare(b)),
    [skills],
  );

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return skills.filter(
      (s) =>
        (!tag || (s.tags ?? []).includes(tag)) &&
        (!q || s.name.toLowerCase().includes(q) || (s.description ?? "").toLowerCase().includes(q)),
    );
  }, [skills, query, tag]);

  const current = skills.find((s) => s.name === open);

  function editFrom(d: SkillDetail) {
    setEditor({ kind: "edit", name: d.name, raw: d.raw });
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      {notice && <p className="sk-muted" role="status">{notice}</p>}

      <section className="settings-section">
        <h3>{t("settings.skills.title")}</h3>
        <p className="muted settings-help">
          {t("settings.skills.help")}
        </p>

        <div className="sk-toolbar">
          <input
            className="input"
            type="search"
            aria-label={t("settings.skills.searchAria")}
            placeholder={t("settings.skills.searchPlaceholder")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <Button size="compact" variant="primary" onClick={() => setWizard(true)}><Sparkles size={13} /> {t("settings.skills.wizard")}</Button>
          <Button size="compact" onClick={() => setEditor({ kind: "new" })}><Plus size={13} /> {t("settings.skills.new")}</Button>
          <Button size="compact" onClick={() => fileRef.current?.click()}><Upload size={13} /> {t("settings.skills.import")}</Button>
          <Button size="compact" onClick={() => void onExportAll()}><Download size={13} /> {t("settings.skills.exportAll")}</Button>
          <Button size="compact" onClick={() => setCatalog((v) => !v)} aria-pressed={catalog}><BookOpen size={13} /> {t("skills.catalog.open")}</Button>
          <input
            ref={fileRef}
            type="file"
            accept=".zip,.md,application/zip,text/markdown"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void onImport(f);
            }}
          />
        </div>

        {allTags.length > 0 && (
          <div className="sk-filter" role="group" aria-label={t("settings.skills.filterAria")}>
            <button type="button" className={`sk-chip ${tag === "" ? "on" : ""}`} aria-pressed={tag === ""} onClick={() => setTag("")}>{t("settings.skills.allTags")}</button>
            {allTags.map((tg) => (
              <button key={tg} type="button" className={`sk-chip ${tag === tg ? "on" : ""}`} aria-pressed={tag === tg} onClick={() => setTag(tag === tg ? "" : tg)}>{tg}</button>
            ))}
          </div>
        )}

        <div className="sk-list">
          {shown.map((sk) => (
            <div key={sk.name} className={`sk-item ${sk.enabled ? "" : "off"}`}>
              <button type="button" className="sk-item-main" onClick={() => setOpen(sk.name)}>
                <span className="sk-item-name">{sk.name}</span>
                {sk.description && <span className="sk-item-desc">{sk.description}</span>}
              </button>
              {sk.trust && sk.trust !== "builtin" && <span className="sk-chip">{TRUST_LABEL[sk.trust] ?? sk.trust}</span>}
              {sk.togglable !== false ? (
                <button
                  type="button"
                  role="switch"
                  aria-checked={sk.enabled}
                  aria-label={t("settings.skills.itemAria", { name: sk.name })}
                  className="switch"
                  onClick={() => void toggleSkill(sk.name, !sk.enabled)}
                >
                  <span className="switch-thumb" />
                </button>
              ) : (
                <span className="sk-muted">{t("settings.skills.alwaysOn")}</span>
              )}
            </div>
          ))}
          {skills.length === 0 && <p className="muted">{t("settings.skills.empty")}</p>}
          {skills.length > 0 && shown.length === 0 && <p className="muted">{t("settings.skills.noMatch")}</p>}
        </div>
      </section>

      {catalog && <CatalogPanel mine={new Set(skills.map((x) => x.name))} onChanged={() => void reload()} />}

      {open && !editor && !wizard && (
        <SkillDrawer
          name={open}
          rev={rev}
          enabled={current?.enabled ?? true}
          togglable={current?.togglable !== false}
          onToggle={(v) => void toggleSkill(open, v)}
          onEdit={editFrom}
          onDeleted={(n) => { setOpen(null); setNotice(t("settings.skills.deleted", { name: n })); void reload(); }}
          onClose={() => setOpen(null)}
        />
      )}

      {editor && (
        <SkillEditor
          editing={editor.kind === "edit" ? { name: editor.name, raw: editor.raw } : undefined}
          initial={editor.kind === "new" ? editor.initial : undefined}
          onClose={() => setEditor(null)}
          onSaved={saved}
        />
      )}

      {wizard && !editor && (
        <SkillWizard
          onClose={() => setWizard(false)}
          onBuilt={saved}
          onScaffold={(form) => { setWizard(false); setEditor({ kind: "new", initial: form }); }}
        />
      )}
    </>
  );
}
