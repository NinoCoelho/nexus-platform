// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * MarkdownEditor — markdown editor with two modes: Visual (WYSIWYG, TipTap)
 * and Code (textarea with toolbar and `[[wiki]]` autocomplete, the `MdEditor`).
 * The source of truth is always the markdown string. In visual mode tasks
 * (`- [ ]`) become clickable checkboxes. The frontmatter (`---…---`) never goes
 * through TipTap: it is split off beforehand and re-attached on output.
 */
import { useMemo, useState } from "react";
import { EditorContent, useEditor, useEditorState, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Markdown } from "@tiptap/markdown";
import { TaskItem, TaskList } from "@tiptap/extension-list";
import MdEditor from "../vault/MdEditor";
import { splitFrontmatter } from "../vault/kind";
import { useT, type I18nKey } from "../../i18n";
import "./markdown-editor.css";

type Mode = "visual" | "code";

type Cmd = { id: string; label?: string; literal?: string; title: I18nKey; active?: string | [string, Record<string, unknown>]; run: (e: Editor) => void };

const CMDS: Cmd[] = [
  { id: "heading", label: "H", title: "vault.md.heading.title", active: ["heading", { level: 2 }], run: (e) => e.chain().focus().toggleHeading({ level: 2 }).run() },
  { id: "bold", label: "N", title: "vault.md.bold.title", active: "bold", run: (e) => e.chain().focus().toggleBold().run() },
  { id: "italic", label: "I", title: "vault.md.italic.title", active: "italic", run: (e) => e.chain().focus().toggleItalic().run() },
  { id: "code", literal: "</>", title: "vault.md.code.title", active: "code", run: (e) => e.chain().focus().toggleCode().run() },
  { id: "list", label: "•", title: "vault.md.list.title", active: "bulletList", run: (e) => e.chain().focus().toggleBulletList().run() },
  { id: "task", label: "☑", title: "vault.md.task.title", active: "taskList", run: (e) => e.chain().focus().toggleTaskList().run() },
  { id: "quote", label: "❝", title: "vault.md.quote.title", active: "blockquote", run: (e) => e.chain().focus().toggleBlockquote().run() },
  {
    id: "link", label: "🔗", title: "vault.md.link.title", active: "link",
    run: (e) => {
      const prev = (e.getAttributes("link").href as string | undefined) ?? "https://";
      const url = window.prompt("URL", prev);
      if (url === null) return;
      if (!url.trim()) e.chain().focus().unsetLink().run();
      else e.chain().focus().extendMarkRange("link").setLink({ href: url.trim() }).run();
    },
  },
];

function Toolbar({ editor }: { editor: Editor }) {
  const { t } = useT();
  // re-render on cursor move to reflect the active state of each button
  const active = useEditorState({
    editor,
    selector: ({ editor: e }) => CMDS.map((c) => {
      if (!c.active) return false;
      return Array.isArray(c.active) ? e.isActive(c.active[0], c.active[1]) : e.isActive(c.active);
    }),
  });
  return (
    <div className="vault-mdbar" role="toolbar" aria-label={t("vault.md.toolbar")}>
      {CMDS.map((c, i) => (
        <button
          key={c.id}
          type="button"
          className={`vault-mdbtn${active[i] ? " on" : ""}`}
          title={t(c.title)}
          aria-label={t(c.title)}
          aria-pressed={!!active[i]}
          onClick={() => c.run(editor)}
        >
          {c.label ?? c.literal}
        </button>
      ))}
    </div>
  );
}

function VisualEditor({ body, label, onBody }: { body: string; label: string; onBody: (md: string) => void }) {
  const editor = useEditor({
    extensions: [
      StarterKit.configure({ link: { openOnClick: false, autolink: true } }),
      TaskList,
      TaskItem.configure({ nested: true }),
      Markdown,
    ],
    content: body,
    contentType: "markdown",
    editorProps: { attributes: { class: "mde-content markdown", "aria-label": label, role: "textbox", "aria-multiline": "true" } },
    onUpdate: ({ editor: e }) => onBody(e.getMarkdown()),
  });
  if (!editor) return null;
  return (
    <div className="vault-mdeditor mde-visual">
      <Toolbar editor={editor} />
      <EditorContent editor={editor} />
    </div>
  );
}

export default function MarkdownEditor({
  value, onChange, label, defaultMode = "visual",
}: { value: string; onChange: (v: string) => void; label: string; defaultMode?: Mode }) {
  const { t } = useT();
  const [mode, setMode] = useState<Mode>(defaultMode);
  const { frontmatter, body } = useMemo(() => splitFrontmatter(value), [value]);
  // the VisualEditor reads the body only on mount; its edits must not reinitialize it
  const [initialBody, setInitialBody] = useState(body);
  const [epoch, setEpoch] = useState(0);

  function switchTo(next: Mode) {
    if (next === mode) return;
    setInitialBody(splitFrontmatter(value).body);
    setEpoch((n) => n + 1);
    setMode(next);
  }

  return (
    <div className="mde">
      <div className="mde-modes" role="tablist" aria-label={label}>
        {(["visual", "code"] as const).map((m) => (
          <button key={m} type="button" role="tab" aria-selected={mode === m} className={`mde-mode${mode === m ? " on" : ""}`} onClick={() => switchTo(m)}>
            {t(m === "visual" ? "vault.md.mode.visual" : "vault.md.mode.code")}
          </button>
        ))}
      </div>
      {mode === "visual" ? (
        <VisualEditor key={epoch} body={initialBody} label={label} onBody={(md) => onChange(frontmatter + md)} />
      ) : (
        <MdEditor label={label} value={value} onChange={onChange} />
      )}
    </div>
  );
}
