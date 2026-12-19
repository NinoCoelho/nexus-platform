// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog, toast } from "../ui";
import { errorMessage, useT } from "../../i18n";

type KbTree = { spaces: { space: string; docs: { path: string }[] }[]; can_write: boolean };

/** Publica o conteúdo da nota do vault como documento da Base de Conhecimento (espaço + caminho). */
export default function PublishKbDialog({
  open, vaultPath, content, onClose, onPublished,
}: { open: boolean; vaultPath: string; content: string; onClose: () => void; onPublished: (uri: string) => void }) {
  const { t } = useT();
  const [tree, setTree] = useState<KbTree | null>(null);
  const [space, setSpace] = useState("");
  const [path, setPath] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setErr("");
    setPath(vaultPath.split("/").pop() ?? vaultPath);
    api<KbTree>("GET", "/kb/tree")
      .then((tr) => { setTree(tr); setSpace((s) => s || tr.spaces[0]?.space || ""); })
      .catch((e) => { setTree(null); setErr(errorMessage(e)); });
  }, [open, vaultPath]);

  const full = useMemo(() => {
    const p = path.trim().replace(/^\/+/, "");
    return p && !p.toLowerCase().endsWith(".md") ? `${p}.md` : p;
  }, [path]);
  const exists = !!tree?.spaces.find((s) => s.space === space)?.docs.some((d) => d.path === full);

  async function publish() {
    if (!space || !full) { setErr(t("vault.publishKb.needBoth")); return; }
    setBusy(true);
    setErr("");
    try {
      const r = await api<{ uri: string }>("PUT", "/kb/doc", { space, path: full, content });
      toast(t("vault.publishKb.done", { uri: r.uri }), "success");
      onPublished(r.uri);
      onClose();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const [hintA, hintB] = t("vault.publishKb.hint", { path: "\u0001" }).split("\u0001");
  return (
    <Dialog open={open} title={t("vault.publishKb.title")} onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("vault.publishKb.cancel")}</Button>
          <Button variant={exists ? "destructive" : "primary"} disabled={busy || !tree?.spaces.length} onClick={() => void publish()}>
            {exists ? t("vault.publishKb.overwrite") : t("vault.publishKb.confirm")}
          </Button>
        </>
      }>
      <p className="vault-move-hint">{hintA}<code>{vaultPath}</code>{hintB}</p>
      {tree && !tree.spaces.length ? (
        <p className="vault-move-hint">{t("vault.publishKb.noSpaces")}</p>
      ) : (
        <>
          <label className="vault-field">
            <span>{t("vault.publishKb.space")}</span>
            <select value={space} onChange={(e) => setSpace(e.target.value)} aria-label={t("vault.publishKb.space")}>
              {tree?.spaces.map((s) => <option key={s.space} value={s.space}>{s.space}</option>)}
            </select>
          </label>
          <label className="vault-field">
            <span>{t("vault.publishKb.path")}</span>
            <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="policies/vacation.md"
              onKeyDown={(e) => { if (e.key === "Enter") void publish(); }} />
          </label>
          {exists && <p className="vault-move-hint" role="alert">{t("vault.publishKb.exists", { path: full })}</p>}
        </>
      )}
      {err && <p className="vault-move-hint" role="alert">{err}</p>}
    </Dialog>
  );
}
