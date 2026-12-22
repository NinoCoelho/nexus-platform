// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// One window per meeting note: the support material the assistant wrote (markdown, mermaid diagrams), meant to be
// kept open next to the meeting like a sticky note. The content comes from Rust (it holds the credentials).
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import "@fontsource-variable/newsreader/opsz.css";
import "@fontsource-variable/newsreader/opsz-italic.css";
import "@fontsource-variable/ibm-plex-sans";
import "@fontsource/ibm-plex-mono/400.css";
import "./styles.css";
import { renderMarkdown, splitFrontmatter } from "./note-md.ts";

const body = document.getElementById("note-body")!;
const head = document.getElementById("note-head")!;
const theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "default";
document.documentElement.dataset.scheme = theme === "dark" ? "dark" : "light";

const TEMPLATE = "meetings/report-template.md";
const DELETABLE = /^meetings\/[^/]+\/(note\.md|artifacts\/[^/]+\.md)$/;
const IC = {
  copy: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
  ok: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7"/></svg>',
  x: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
};
const T = (() => {
  const l = (navigator.language || "en").slice(0, 2);
  return l === "pt" ? { copy: "Copiar o texto", copied: "Copiado", keep: "Manter o arquivo no cofre e fechar", del: "Apagar este documento do cofre", confirm: "Apagar este documento? Não dá para desfazer.", copyDiagram: "Copiar o código do diagrama" }
    : l === "es" ? { copy: "Copiar el texto", copied: "Copiado", keep: "Mantener el archivo en el vault y cerrar", del: "Borrar este documento del vault", confirm: "¿Borrar este documento? No se puede deshacer.", copyDiagram: "Copiar el código del diagrama" }
    : { copy: "Copy the text", copied: "Copied", keep: "Keep the file in the vault and close", del: "Delete this document from the vault", confirm: "Delete this document? This cannot be undone.", copyDiagram: "Copy the diagram code" };
})();

async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch {
    // WebView without clipboard permission: the classic fallback
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.append(ta); ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  }
}

function iconBtn(cls: string, title: string, svg: string, fn: () => void): HTMLButtonElement {
  const b = document.createElement("button");
  b.type = "button"; b.className = `note-ic ${cls}`; b.title = title; b.setAttribute("aria-label", title); b.innerHTML = svg;
  b.onclick = fn;
  return b;
}

/** copy (always), ✓ keep + ✗ delete (for the meeting's drafts and report) */
function toolbar(path: string, getText: () => string): HTMLElement {
  const bar = document.createElement("div");
  bar.className = "note-tools";
  const copy = iconBtn("copy", T.copy, IC.copy, async () => {
    if (await copyText(getText())) { copy.classList.add("did"); copy.title = T.copied; setTimeout(() => { copy.classList.remove("did"); copy.title = T.copy; }, 1200); }
  });
  bar.append(copy);
  // two clicks, no native dialog: the first arms the button (red, new hint), the second deletes; it disarms after 3 s
  let armed: ReturnType<typeof setTimeout> | undefined;
  const del = iconBtn("del", T.del, IC.x, async () => {
    if (!armed) {
      del.classList.add("armed"); del.title = T.confirm;
      armed = setTimeout(() => { armed = undefined; del.classList.remove("armed"); del.title = T.del; }, 3000);
      return;
    }
    clearTimeout(armed);
    try { await invoke("artifact_delete", { path }); } catch (e) { body.textContent = String(e); }
  });
  if (DELETABLE.test(path)) {
    bar.append(
      iconBtn("keep", T.keep, IC.ok, () => { void getCurrentWindow().close(); }),
      del,
    );
  }
  return bar;
}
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
    head.querySelector(".note-tools")?.remove();
    head.append(toolbar(r.path, () => md.trim()));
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
        // a diagram is usually pasted somewhere else for the team: one click copies its mermaid code
        const c = iconBtn("copy dg", T.copyDiagram, IC.copy, async () => { if (await copyText(src)) { c.classList.add("did"); setTimeout(() => c.classList.remove("did"), 1200); } });
        el.append(c);
      } catch {
        // a diagram the model got wrong stays readable as code instead of an error bomb
        el.classList.add("failed");
        el.textContent = src;
      }
    }
  }
}

main().catch((e) => { body.textContent = String(e); });
