// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { Dialog, toast } from "../ui";
import { errorMessage, useT } from "../../i18n";

type Proposal = {
  id: string; user_email: string; space: string; path: string; title: string;
  content: string; reason: string; created_at: string; exists: boolean; space_exists: boolean;
};

/** Fila de documentos sugeridos pelo agente: master / kb-editor revisa, ajusta o destino e aprova ou recusa. */
export default function ProposalsDialog({
  open, spaces, onClose, onChanged,
}: { open: boolean; spaces: string[]; onClose: () => void; onChanged: () => void }) {
  const { t } = useT();
  const [items, setItems] = useState<Proposal[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [space, setSpace] = useState("");
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await api<{ proposals: Proposal[] }>("GET", "/kb/proposals");
      setItems(r.proposals);
      setSel((cur) => (r.proposals.some((p) => p.id === cur) ? cur : r.proposals[0]?.id ?? null));
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }, []);
  useEffect(() => { if (open) void load(); }, [open, load]);

  const cur = items?.find((p) => p.id === sel) ?? null;
  useEffect(() => {
    if (cur) { setSpace(cur.space); setPath(cur.path); }
  }, [cur?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const targetExists = !!cur && space === cur.space && path === cur.path ? cur.exists : false;

  async function decide(kind: "approve" | "reject", overwrite = false) {
    if (!cur) return;
    setBusy(true);
    try {
      await api("POST", `/kb/proposals/${cur.id}/${kind}`, kind === "approve" ? { space, path, overwrite } : {});
      toast(t(kind === "approve" ? "kb.prop.approved" : "kb.prop.rejected"), "success");
      onChanged();
      await load();
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} title={t("kb.prop.title")} onClose={onClose}
      actions={<Button variant="ghost" onClick={onClose}>{t("kb.close")}</Button>}>
      {items && items.length === 0 && <p className="vault-move-hint">{t("kb.prop.empty")}</p>}
      {items && items.length > 0 && (
        <>
          <p className="vault-move-hint">{t("kb.prop.help")}</p>
          <label className="vault-field">
            <span>{t("kb.prop.pick")}</span>
            <select value={sel ?? ""} onChange={(e) => setSel(e.target.value)} aria-label={t("kb.prop.pick")}>
              {items.map((p) => (
                <option key={p.id} value={p.id}>{p.title || p.path} — {p.user_email}</option>
              ))}
            </select>
          </label>
          {cur && (
            <>
              {cur.reason && <p className="vault-move-hint">{t("kb.prop.reason", { reason: cur.reason })}</p>}
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>{t("kb.field.space")}</span>
                  <select value={space} onChange={(e) => setSpace(e.target.value)}>
                    {!spaces.includes(space) && <option value={space}>{space} ({t("kb.prop.newSpace")})</option>}
                    {spaces.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </label>
                <label className="settings-field">
                  <span>{t("kb.field.path")}</span>
                  <input value={path} onChange={(e) => setPath(e.target.value)} />
                </label>
              </div>
              {!spaces.includes(space) && <p className="vault-move-hint" role="alert">{t("kb.prop.spaceMissing")}</p>}
              {targetExists && <p className="vault-move-hint" role="alert">{t("kb.prop.exists")}</p>}
              <article className="vault-content" style={{ maxHeight: "40vh", overflow: "auto" }}>
                <RichMarkdown text={cur.content} />
              </article>
              <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                <Button variant={targetExists ? "destructive" : "primary"} disabled={busy || !spaces.includes(space)}
                  onClick={() => void decide("approve", targetExists)}>
                  {targetExists ? t("kb.prop.approveOverwrite") : t("kb.prop.approve")}
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => void decide("reject")}>{t("kb.prop.reject")}</Button>
              </div>
            </>
          )}
        </>
      )}
    </Dialog>
  );
}
