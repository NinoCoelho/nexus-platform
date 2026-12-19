// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState, type ReactNode } from "react";
import { FileText } from "lucide-react";
import { VaultPreview } from "./VaultLink";

/** `#caminho/arquivo.ext` ou `#"caminho com espaço.ext"` — só vira chip se tiver extensão. */
const REF_RE = /(^|\s)#("([^"\n]+\.[A-Za-z0-9]{1,8})"|([^\s#"]+\.[A-Za-z0-9]{1,8}))(?=$|[\s.,;:!?)])/g;

/** Texto da mensagem do usuário: referências `#arquivo` viram chips que abrem o preview. */
export function UserText({ text }: { text: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(REF_RE)) {
    const path = m[3] ?? m[4];
    const start = (m.index ?? 0) + m[1].length;
    if (start > last) parts.push(text.slice(last, start));
    parts.push(
      <button key={start} type="button" className="att-chip sent hash-ref" title={path} onClick={() => setOpen(path)}>
        <FileText size={13} />
        <span className="att-name">{path.slice(path.lastIndexOf("/") + 1)}</span>
      </button>,
    );
    last = start + m[2].length + 1;
  }
  if (!parts.length) return <>{text}</>;
  if (last < text.length) parts.push(text.slice(last));
  return (
    <>
      {parts}
      {open && <VaultPreview path={open} onClose={() => setOpen(null)} />}
    </>
  );
}
