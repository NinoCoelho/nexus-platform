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

async function main(): Promise<void> {
  const label = getCurrentWindow().label;
  const r = await invoke<{ path: string; content: string }>("artifact_content", { label });
  const { meta, body: md } = splitFrontmatter(r.content);
  const title = meta.title || r.path.split("/").pop() || "Nexus";
  document.title = title;
  head.innerHTML = `<span class="note-title"></span><span class="note-path"></span>`;
  head.querySelector(".note-title")!.textContent = title;
  head.querySelector(".note-path")!.textContent = r.path;
  body.innerHTML = renderMarkdown(md);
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
