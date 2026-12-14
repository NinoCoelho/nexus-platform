// Seção "Skills" do diálogo de configurações.
//
// Busca o catálogo de skills por conta própria — a seção só monta quando
// fica ativa (effect de mount). Lista com busca/filtro por tag, gaveta de
// detalhe, editor, assistente de criação e importar/exportar.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Download, Plus, Sparkles, Upload } from "lucide-react";

import { Button } from "../../Button";
import {
  errText,
  exportSkillsArchive,
  importSkillsArchive,
  skillsApi,
  type SkillDetail,
  type SkillItem,
} from "../../skills/api";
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
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [rev, setRev] = useState(0);
  const [editor, setEditor] = useState<EditorState>(null);
  const [wizard, setWizard] = useState(false);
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
        if (!p) throw new Error("SKILL.md sem name/description legíveis no frontmatter");
        await skillsApi.create(p.name, raw);
        setNotice(`Importada: ${p.name}`);
      } else {
        const r = await importSkillsArchive(file);
        setNotice(
          `Importadas: ${r.imported.length}` +
            (r.skipped.length ? ` · ignoradas: ${r.skipped.map((s) => `${s.name} (${s.reason})`).join(", ")}` : ""),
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
        <h3>Skills</h3>
        <p className="muted settings-help">
          Desligue o que você não usa: a skill sai do catálogo do agente na
          próxima mensagem (religar devolve). Clique numa skill para ver o
          conteúdo, os segredos que ela exige e editar.
        </p>

        <div className="sk-toolbar">
          <input
            className="input"
            type="search"
            aria-label="Buscar skills"
            placeholder="Buscar por nome ou descrição…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <Button size="compact" variant="primary" onClick={() => setWizard(true)}><Sparkles size={13} /> Assistente</Button>
          <Button size="compact" onClick={() => setEditor({ kind: "new" })}><Plus size={13} /> Nova</Button>
          <Button size="compact" onClick={() => fileRef.current?.click()}><Upload size={13} /> Importar</Button>
          <Button size="compact" onClick={() => void onExportAll()}><Download size={13} /> Exportar tudo</Button>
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
          <div className="sk-filter" role="group" aria-label="Filtrar por tag">
            <button type="button" className={`sk-chip ${tag === "" ? "on" : ""}`} aria-pressed={tag === ""} onClick={() => setTag("")}>todas</button>
            {allTags.map((t) => (
              <button key={t} type="button" className={`sk-chip ${tag === t ? "on" : ""}`} aria-pressed={tag === t} onClick={() => setTag(tag === t ? "" : t)}>{t}</button>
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
                  aria-label={`Skill ${sk.name}`}
                  className="switch"
                  onClick={() => void toggleSkill(sk.name, !sk.enabled)}
                >
                  <span className="switch-thumb" />
                </button>
              ) : (
                <span className="sk-muted">sempre ligada</span>
              )}
            </div>
          ))}
          {skills.length === 0 && <p className="muted">nenhuma skill no seu plano</p>}
          {skills.length > 0 && shown.length === 0 && <p className="muted">nenhuma skill corresponde ao filtro</p>}
        </div>
      </section>

      {open && !editor && !wizard && (
        <SkillDrawer
          name={open}
          rev={rev}
          enabled={current?.enabled ?? true}
          togglable={current?.togglable !== false}
          onToggle={(v) => void toggleSkill(open, v)}
          onEdit={editFrom}
          onDeleted={(n) => { setOpen(null); setNotice(`Excluída: ${n}`); void reload(); }}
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
