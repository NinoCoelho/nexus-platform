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
