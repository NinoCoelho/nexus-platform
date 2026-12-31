// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Shared folders: the ones you belong to, who has access (people and groups by name), and asking for access.

import { useCallback, useEffect, useState } from "react";
import { FolderOpen, Plus, Trash2, X } from "lucide-react";
import { api } from "../../api";
import { useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import FolderHistory from "./FolderHistory";
import PeoplePicker from "./PeoplePicker";
import {
  canManage, granteeName, pendingFirst, sharedPath, validFolderName, type Grantee, type Role, type Subject,
} from "./model";
import { Avatar, Empty, PaneIntro, RoleBadge, RoleSelect, type Guard } from "./parts";
import type { Req } from "./InboxPane";
import { useConfirm } from "../../hooks/useConfirm";

type Folder = { id: string; name: string; role: Role; owner_user_id: string; owner_email: string };
type Detail = Folder & { grants?: (Grantee & { granted_by: string })[] };

export default function FoldersPane({ guard, onOpenInVault, me, initialId = null }: {
  /** Folder to start on (opened from a notice). */
  initialId?: string | null;
  guard: Guard; onOpenInVault: (p: string) => void; me: string;
}) {
  const { t } = useT();
  const [folders, setFolders] = useState<Folder[] | null>(null);
  const [selId, setSelId] = useState<string | null>(initialId);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");

  const load = useCallback(() => guard(async () => setFolders(await api<Folder[]>("GET", "/api/shared-folders"))), [guard]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { if (folders && selId === null && folders.length) setSelId(folders[0].id); }, [folders, selId]);

  const create = () => guard(async () => {
    const f = await api<Folder>("POST", "/api/shared-folders", { name: name.trim() });
    setName(""); setCreating(false); await load(); setSelId(f.id);
  });

  if (folders === null) return <p className="co-hint">{t("common.loading")}</p>;
  return (
    <div className="co-split">
      <aside className="co-side">
        <PaneIntro title={t("collab.folders.title")} text={t("collab.folders.hint")} />
        {creating ? (
          <form className="co-newform" onSubmit={(e) => { e.preventDefault(); if (validFolderName(name)) void create(); }}>
            <input className="input" autoFocus value={name} onChange={(e) => setName(e.target.value)}
              placeholder={t("collab.folders.namePh")} aria-label={t("collab.folders.namePh")} />
            {name && !validFolderName(name) && <p className="co-error">{t("collab.folders.invalidName")}</p>}
            <div className="co-row-actions">
              <Button type="submit" variant="primary" size="compact" disabled={!validFolderName(name)}>{t("collab.folders.create")}</Button>
              <Button type="button" variant="ghost" size="compact" onClick={() => { setCreating(false); setName(""); }}>{t("common.cancel")}</Button>
            </div>
          </form>
        ) : (
          <Button variant="primary" size="compact" onClick={() => setCreating(true)}><Plus size={14} /> {t("collab.folders.new")}</Button>
        )}
        {folders.length > 0 && (
          <ul className="co-folder-list">
            {folders.map((f) => (
              <li key={f.id}>
                <button className={`co-folder ${selId === f.id ? "on" : ""}`} onClick={() => setSelId(f.id)}>
                  <FolderOpen size={16} aria-hidden />
                  <span className="co-folder-main">
                    <strong>{f.name}</strong>
                    <small>{f.owner_email === me ? t("collab.folders.ownedByMe") : t("collab.folders.ownedBy", { owner: f.owner_email })}</small>
                  </span>
                  <RoleBadge role={f.role} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <AskAccess guard={guard} onSent={load} />
      </aside>
      <section className="co-main">
        {selId && folders.some((f) => f.id === selId) ? (
          <FolderDetail key={selId} id={selId} guard={guard} me={me} onOpenInVault={onOpenInVault}
            onGone={() => { setSelId(null); void load(); }} />
        ) : (
          <Empty title={t("collab.folders.emptyTitle")} text={t("collab.folders.emptyText")} />
        )}
      </section>
    </div>
  );
}

function FolderDetail({ id, guard, me, onOpenInVault, onGone }: {
  id: string; guard: Guard; me: string; onOpenInVault: (p: string) => void; onGone: () => void;
}) {
  const { t } = useT();
  const [d, setD] = useState<Detail | null>(null);
  const [who, setWho] = useState<Subject | null>(null);
  const [role, setRole] = useState<Role>("editor");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [typed, setTyped] = useState("");

  const load = useCallback(() => guard(async () => setD(await api<Detail>("GET", `/api/shared-folders/${id}`))), [guard, id]);
  useEffect(() => { void load(); }, [load]);
  const [confirm, confirmEl] = useConfirm();
  if (!d) return <p className="co-hint">{t("common.loading")}</p>;

  const manage = canManage(d.role);
  const everyone = t("collab.picker.everyone");
  const put = (type: Subject["type"], sid: string, r: Role) => guard(async () => {
    await api("PUT", `/api/shared-folders/${id}/grants`, { subject_type: type, subject_id: sid, role: r });
    await load();
  });
  const add = () => who && put(who.type, who.id, role).then(() => setWho(null));
  const revoke = async (g: Grantee) => {
    if (!(await confirm({ title: t("collab.folders.removeTitle"), message: t("collab.folders.removeConfirm", { name: granteeName(g, everyone), folder: d.name }), confirmLabel: t("collab.folders.removeTitle") }))) return;
    await guard(async () => {
      await api("DELETE", `/api/shared-folders/${id}/grants/${g.subject_type}/${encodeURIComponent(g.subject_id)}`);
      await load();
    });
  };
  const remove = () => guard(async () => {
    await api("DELETE", `/api/shared-folders/${id}?confirm=${encodeURIComponent(d.name)}`);
    onGone();
  });
  const taken = (d.grants ?? []).map((g) => `${g.subject_type}:${g.subject_id}`);

  return (
    <div className="co-stack">
      {confirmEl}
      <header className="co-detail-head">
        <div>
          <h3>{d.name}</h3>
          <p className="co-sub">
            {t("collab.folders.yourRole")} <RoleBadge role={d.role} /> · {t(`collab.role.${d.role}.desc` as I18nKey)}
          </p>
        </div>
        <Button variant="secondary" size="compact" onClick={() => onOpenInVault(sharedPath(d.name))}>
          <FolderOpen size={14} /> {t("collab.folders.open")}
        </Button>
      </header>

      <section>
        <h4>{manage ? t("collab.folders.members") : t("collab.folders.ownerHeading")}</h4>
        <ul className="co-members">
          <li className="co-member">
            <Avatar label={d.owner_email} />
            <span className="co-grow">{d.owner_email === me ? t("collab.folders.you", { email: d.owner_email }) : d.owner_email}</span>
            <span className="co-role-badge co-role-manager">{t("collab.folders.owner")}</span>
          </li>
          {(d.grants ?? []).map((g) => {
            const label = granteeName(g, everyone);
            return (
              <li key={`${g.subject_type}:${g.subject_id}`} className="co-member">
                <Avatar label={label} />
                <span className="co-grow">
                  {label}
                  {g.subject_type === "group" && <small className="co-tag">{t("collab.picker.group")}</small>}
                </span>
                {manage ? (
                  <>
                    <RoleSelect value={g.role} label={t("collab.folders.changeRole", { name: label })} onChange={(r) => put(g.subject_type, g.subject_id, r)} />
                    <button className="co-icon-btn" onClick={() => void revoke(g)} aria-label={t("collab.folders.remove", { name: label })} title={t("collab.folders.remove", { name: label })}><X size={14} /></button>
                  </>
                ) : <RoleBadge role={g.role} />}
              </li>
            );
          })}
          {manage && !(d.grants ?? []).length && <li className="co-hint">{t("collab.folders.onlyYou")}</li>}
        </ul>
        {!manage && <p className="co-hint">{t("collab.folders.cantSeeMembers")}</p>}
      </section>

      {manage && (
        <section className="co-add">
          <h4>{t("collab.folders.addTitle")}</h4>
          <PeoplePicker value={who} onChange={setWho} exclude={taken} />
          <div className="co-add-row">
            <RoleSelect value={role} onChange={setRole} />
            <Button variant="primary" size="compact" disabled={!who} onClick={add}>{t("collab.folders.grant")}</Button>
          </div>
        </section>
      )}

      {manage && <FolderHistory folderId={id} guard={guard} version={d} />}

      {manage && (
        <details className="co-danger">
          <summary>{t("collab.folders.dangerZone")}</summary>
          <p className="co-hint">{t("collab.folders.deleteWarn")}</p>
          <Button variant="destructive" size="compact" onClick={() => { setTyped(""); setConfirmDelete(true); }}><Trash2 size={14} /> {t("collab.folders.delete")}</Button>
        </details>
      )}

      <Dialog
        open={confirmDelete} title={t("collab.folders.deleteTitle", { name: d.name })} onClose={() => setConfirmDelete(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>{t("common.cancel")}</Button>
            <Button variant="destructive" disabled={typed !== d.name} onClick={() => { setConfirmDelete(false); void remove(); }}>{t("collab.folders.delete")}</Button>
          </>
        }
      >
        <p style={{ marginTop: 0 }}>{t("collab.folders.deleteConfirm", { name: d.name })}</p>
        <input className="input" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} aria-label={t("collab.folders.deleteType")} placeholder={d.name} />
      </Dialog>
    </div>
  );
}

/** "Ask for access": folders you cannot see are not listed, so you ask by name. */
function AskAccess({ guard, onSent }: { guard: Guard; onSent: () => Promise<void> | void }) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("editor");
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(false);
  const [mine, setMine] = useState<Req[]>([]);

  const load = useCallback(() => guard(async () => {
    setMine(pendingFirst(await api<Req[]>("GET", "/api/shared-access-requests?scope=mine&status=")).slice(0, 8));
  }), [guard]);
  useEffect(() => { void load(); }, [load]);

  const send = () => guard(async () => {
    await api("POST", "/api/shared-access-requests", { name: name.trim(), role, note: note.trim() });
    setName(""); setNote(""); setSent(true); await load(); await onSent();
  });

  return (
    <div className="co-ask">
      <button className="co-linkbtn" onClick={() => { setOpen(!open); setSent(false); }} aria-expanded={open}>
        {t("collab.requests.askTitle")}
      </button>
      {open && (
        <form className="co-newform" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void send(); }}>
          <p className="co-hint">{t("collab.requests.askHint")}</p>
          <input className="input" value={name} onChange={(e) => { setName(e.target.value); setSent(false); }}
            placeholder={t("collab.requests.askName")} aria-label={t("collab.requests.askName")} />
          <input className="input" value={note} onChange={(e) => setNote(e.target.value)}
            placeholder={t("collab.requests.notePh")} aria-label={t("collab.requests.notePh")} />
          <div className="co-row-actions">
            <RoleSelect value={role} onChange={setRole} />
            <Button type="submit" size="compact" variant="primary" disabled={!name.trim()}>{t("collab.requests.askSend")}</Button>
          </div>
          {sent && <p className="co-ok" role="status">{t("collab.requests.sent")}</p>}
        </form>
      )}
      {mine.length > 0 && <p className="co-reqs-title">{t("collab.requests.mine")}</p>}
      {mine.length > 0 && (
        <ul className="co-reqs" aria-label={t("collab.requests.mine")}>
          {mine.map((r) => (
            <li key={r.id}>
              <span className="co-grow">{r.folder_name}</span>
              <span className={`co-status co-status-${r.status}`}>{t(`collab.requests.status.${r.status}` as I18nKey)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

