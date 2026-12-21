// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// One window per meeting note: the support material the assistant wrote (markdown, mermaid diagrams), meant to be
// kept open next to the meeting like a sticky note. The content comes from Rust (it holds the credentials).
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import "./styles.css";
import { renderMarkdown, splitFrontmatter } from "./note-md.ts";

const body = document.getElementById("note-body")!;
const head = document.getElementById("note-head")!;
const theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "default";
document.documentElement.dataset.scheme = theme === "dark" ? "dark" : "light";

const TEMPLATE = "meetings/report-template.md";
const L = (() => {
  const l = (navigator.language || "en").slice(0, 2);
  return l === "pt" ? { edit: "Editar", save: "Salvar", cancel: "Cancelar", saved: "Salvo", hint: "Este é o modelo (meta prompt) do relatório final das reuniões. Mude à vontade." }
    : l === "es" ? { edit: "Editar", save: "Guardar", cancel: "Cancelar", saved: "Guardado", hint: "Este es el modelo (meta prompt) del informe final de las reuniones. Cámbialo como quieras." }
    : { edit: "Edit", save: "Save", cancel: "Cancel", saved: "Saved", hint: "This is the meta prompt for the final meeting report. Change it as you like." };
})();

/** The report template is editable right here: the user's own instructions for what the final report looks like. */
function enableEditing(path: string, content: string, show: (md: string) => Promise<void>): void {
  const bar = document.createElement("div");
  bar.className = "note-bar";
  const msg = document.createElement("span");
  msg.className = "note-hint";
  msg.textContent = L.hint;
  const btn = (txt: string, fn: () => void): HTMLButtonElement => { const b = document.createElement("button"); b.type = "button"; b.className = "btn small"; b.textContent = txt; b.onclick = fn; return b; };
  let current = content;
  const view = (): void => {
    bar.replaceChildren(msg, btn(L.edit, edit));
    body.hidden = false;
    body.parentElement?.querySelector("textarea")?.remove();
  };
  const edit = (): void => {
    const ta = document.createElement("textarea");
    ta.className = "note-edit";
    ta.value = current;
    body.hidden = true;
    body.after(ta);
    bar.replaceChildren(btn(L.save, async () => {
      try {
        await invoke("artifact_save", { path, content: ta.value });
        current = ta.value;
        await show(current);
        view();
        msg.textContent = L.saved;
      } catch (e) { msg.textContent = String(e); }
    }), btn(L.cancel, view));
  };
  head.after(bar);
  view();
}

async function main(): Promise<void> {
  const label = getCurrentWindow().label;
  const r = await invoke<{ path: string; content: string }>("artifact_content", { label });
  const show = async (content: string): Promise<void> => {
    const { meta, body: md } = splitFrontmatter(content);
    const title = meta.title || r.path.split("/").pop() || "Nexus";
    document.title = title;
    head.innerHTML = `<span class="note-title"></span><span class="note-path"></span>`;
    head.querySelector(".note-title")!.textContent = title;
    head.querySelector(".note-path")!.textContent = r.path;
    body.innerHTML = renderMarkdown(md);
    await diagrams();
  };
  if (r.path === TEMPLATE) enableEditing(r.path, r.content, show);
  await show(r.content);
}

async function diagrams(): Promise<void> {
  const blocks = Array.from(body.querySelectorAll<HTMLElement>("pre.mermaid"));
  if (blocks.length) {
    const { default: mermaid } = await import("mermaid");
    mermaid.initialize({ startOnLoad: false, theme, securityLevel: "strict" });
    for (const el of blocks) {
      const src = el.textContent ?? "";
      try {
        const { svg } = await mermaid.render(`m${Math.random().toString(36).slice(2)}`, src);
        el.innerHTML = svg;
        el.classList.add("done");
      } catch {
        // a diagram the model got wrong stays readable as code instead of an error bomb
        el.classList.add("failed");
        el.textContent = src;
      }
    }
  }
}

main().catch((e) => { body.textContent = String(e); });
