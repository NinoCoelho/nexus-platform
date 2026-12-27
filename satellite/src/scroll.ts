// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** The parts of a screen that scroll (the chat keeps its own position: it sticks to the bottom). */
const SCROLLERS = ["main", ".wiz-body"];

/**
 * A redraw replaces the whole page, and with it the scroll positions. Call before replacing it; the
 * returned function puts them back.
 */
export function keepScroll(root: ParentNode): () => void {
  const saved = SCROLLERS.map((sel) => root.querySelector(sel)?.scrollTop ?? 0);
  return () => SCROLLERS.forEach((sel, i) => {
    const el = root.querySelector(sel);
    if (el && saved[i]) el.scrollTop = saved[i];
  });
}
