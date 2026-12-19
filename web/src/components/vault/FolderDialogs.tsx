// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { useT } from "../../i18n";

/** Pede um caminho (nova pasta / renomear). Reutilizado pelos dois fluxos. */
export function PathDialog({
  open, title, hint, initial, confirm, onClose, onSubmit,
}: {
  open: boolean; title: string; hint: string; initial: string; confirm: string;
  onClose: () => void; onSubmit: (path: string) => void;
}) {
  const { t } = useT();
  const [value, setValue] = useState(initial);
  useEffect(() => { if (open) setValue(initial); }, [open, initial]);
  const go = () => { const v = value.trim().replace(/^\/+|\/+$/g, ""); if (v) onSubmit(v); };
  return (
    <Dialog open={open} title={title} onClose={onClose}
      actions={<><Button variant="ghost" onClick={onClose}>{t("vault.folderDialog.cancel")}</Button><Button variant="primary" onClick={go}>{confirm}</Button></>}>
      <p className="vault-move-hint">{hint}</p>
      <Input aria-label={t("vault.folderDialog.pathAria")} value={value} onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") go(); }} autoFocus />
    </Dialog>
  );
}
