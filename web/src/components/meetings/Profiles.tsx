// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { FileText, Pencil, Plus } from "lucide-react";
import { api } from "../../api";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { meetings, type Profile } from "./api";
import { profileId, readProfile, writeProfile } from "./model";

const TEMPLATE_PATH = "meetings/report-template.md";
const MAX_PERSONA = 4000; // what the worker reads of a profile
const filePath = (id: string) => `meetings/_profiles/${id}.md`;
const readFile = (path: string) => api<{ content: string }>("GET", `/api/vault/file?${new URLSearchParams({ path })}`).then((r) => r.content);
const writeFile = (path: string, content: string) => api("PUT", "/api/vault/file", { path, content });

/** ``id`` null: a new profile. ``template``: the report format, edited as one text. */
type Editing =
  | { kind: "profile"; id: string | null; content: string; name: string; persona: string }
  | { kind: "template"; content: string };

export default function Profiles({ onOpenInVault }: { onOpenInVault: (path: string) => void }) {
  const { t } = useT();
  const [profiles, setProfiles] = useState<Profile[] | null>(null);
  const [edit, setEdit] = useState<Editing | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(() => {
    meetings.profiles().then(setProfiles).catch((e) => { setProfiles([]); toast((e as Error).message, "error"); });
  }, []);
  useEffect(() => { refresh(); }, [refresh]);

  const guard = async (fn: () => Promise<void>) => {
    setBusy(true);
    try { await fn(); } catch (e) { toast((e as Error).message, "error"); } finally { setBusy(false); }
  };
  const openProfile = (p: Profile) => guard(async () => {
    const content = await readFile(filePath(p.id));
    setEdit({ kind: "profile", id: p.id, content, ...readProfile(content, p.name) });
  });
  const openTemplate = () => guard(async () => setEdit({ kind: "template", content: await readFile(TEMPLATE_PATH) }));

  const path = edit?.kind === "template" ? TEMPLATE_PATH : edit?.id ? filePath(edit.id) : "";
  const newId = edit?.kind === "profile" && !edit.id ? profileId(edit.name) : "";
  const taken = !!newId && !!profiles?.some((p) => p.id === newId);
  const valid = !!edit && (edit.kind === "template" ? !!edit.content.trim() : !!edit.name.trim() && (!!edit.id || (!!newId && !taken)));

  const save = () => guard(async () => {
    if (!edit) return;
    if (edit.kind === "template") await writeFile(TEMPLATE_PATH, edit.content);
    else await writeFile(path || filePath(newId), writeProfile(edit.content, edit.name, edit.persona));
    setEdit(null);
    refresh();
  });
  const remove = (id: string) => guard(async () => {
    await api("DELETE", `/api/vault/file?${new URLSearchParams({ path: filePath(id) })}`);
    setEdit(null);
    refresh();
  });

  return (
    <>
      <div className="mt-head">
        <p className="mt-note mt-grow">{t("meetings.profiles.hint")}</p>
        <Button size="compact" onClick={() => setEdit({ kind: "profile", id: null, content: "", name: "", persona: "" })}><Plus size={14} /> {t("meetings.profiles.new")}</Button>
      </div>
      {profiles?.length === 0 && <p className="mt-note">{t("meetings.profiles.none")}</p>}
      <ul className="mt-cards">
        {profiles?.map((p) => (
          <li key={p.id}>
            <button type="button" className="mt-card" onClick={() => void openProfile(p)}>
              <span className="mt-card-head"><span className="mt-name">{p.name}</span><Pencil size={14} aria-hidden /></span>
              {p.summary && <span className="mt-summary">{p.summary}</span>}
            </button>
          </li>
        ))}
      </ul>

      <h3 className="mt-sub">{t("meetings.template.title")}</h3>
      <button type="button" className="mt-card mt-card-row" onClick={() => void openTemplate()}>
        <FileText size={16} aria-hidden />
        <span className="mt-grow"><span className="mt-name">{t("meetings.template")}</span><span className="mt-summary">{t("meetings.template.hint")}</span></span>
        <Pencil size={14} aria-hidden />
      </button>

      <Dialog
        wide
        open={!!edit}
        title={edit?.kind === "template" ? t("meetings.template") : edit?.id ? t("meetings.profiles.edit") : t("meetings.profiles.new")}
        onClose={() => setEdit(null)}
        actions={<>
          {edit?.kind === "profile" && edit.id && <Button variant="ghost" onClick={() => setDeleting(edit.id)}>{t("meetings.delete")}</Button>}
          {path && <Button variant="ghost" onClick={() => onOpenInVault(path)}>{t("meetings.openInVault")}</Button>}
          <span className="mt-grow" />
          <Button variant="ghost" onClick={() => setEdit(null)}>{t("meetings.cancel")}</Button>
          <Button variant="primary" loading={busy} disabled={!valid} onClick={() => void save()}>{t("meetings.save")}</Button>
        </>}
      >
        {edit?.kind === "profile" && <>
          <label className="mt-field">
            <span>{t("meetings.profiles.name")}</span>
            <input className="input" autoFocus value={edit.name} maxLength={60} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
          </label>
          {taken && <p className="mt-err">{t("meetings.profiles.taken")}</p>}
          <label className="mt-field">
            <span>{t("meetings.profiles.persona")}</span>
            <textarea className="input" rows={12} value={edit.persona} placeholder={t("meetings.profiles.stub")} onChange={(e) => setEdit({ ...edit, persona: e.target.value })} />
          </label>
          {edit.persona.length > MAX_PERSONA && <p className="mt-err">{t("meetings.profiles.tooLong", { max: MAX_PERSONA })}</p>}
        </>}
        {edit?.kind === "template" && (
          <label className="mt-field">
            <span>{t("meetings.template.hint")}</span>
            <textarea className="input" rows={18} value={edit.content} onChange={(e) => setEdit({ ...edit, content: e.target.value })} />
          </label>
        )}
      </Dialog>
      <ConfirmDialog
        open={deleting !== null}
        title={t("meetings.delete")}
        message={t("meetings.profiles.deleteConfirm", { name: (edit?.kind === "profile" && edit.name) || "" })}
        confirmLabel={t("meetings.delete")}
        destructive
        onClose={() => setDeleting(null)}
        onConfirm={() => { if (deleting) void remove(deleting); }}
      />
    </>
  );
}
