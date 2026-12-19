// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Copia markdown (text/plain) e, se houver, HTML (text/html) de uma vez.
 *  Editores rich-text colam o HTML; editores de texto puro colam o markdown. */
export async function copyRich(markdown: string, html?: string): Promise<void> {
  if (html && typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/plain": new Blob([markdown], { type: "text/plain" }),
          "text/html": new Blob([html], { type: "text/html" }),
        }),
      ]);
      return;
    } catch {
      /* cai no fallback de texto puro */
    }
  }
  await navigator.clipboard.writeText(markdown);
}
