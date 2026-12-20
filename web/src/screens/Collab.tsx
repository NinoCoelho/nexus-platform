// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Collaboration: inbox (assignments, access requests), shared folders and who can use them,
// access requests to decide or file, and skills shared at the source.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { errorMessage, useT, type I18nKey } from "../i18n";
import { Button } from "../components/Button";
import { Tabs } from "../components/Tabs";
import { Badge, EmptyState } from "../components/ui";
import {
  ROLES, canManage, inboxKindKey, inboxTarget, pendingAccess, sharedPath, unreadCount, validFolderName,
  type FolderAccess, type Grant, type InboxItem, type Role,
} from "../components/collab/model";
import "../styles/collab.css";

type Folder = { id: string; name: string; role: Role; owner_user_id: string };
type FolderDetail = Folder & { grants?: (Grant & { granted_by: string })[] };
type Req = {
  id: string; folder_id: string; folder_name: string; requester_email: string; role: Role;
  note: string; status: "pending" | "approved" | "denied";
};
type MySkill = { id: string; name: string; grants: { subject_type: string; subject_id: string }[]; folders: { name: string; role: Role }[] };
type SkillsResp = { mine: MySkill[]; shared_with_me: { name: string; owner: string }[] };

type TabId = "inbox" | "folders" | "requests" | "skills";

export default function Collab({ onOpenInVault, onUnread }: {
  onOpenInVault: (path: string) => void;
  onUnread?: (n: number) => void;
}) {
  const { t } = useT();
  const [tab, setTab] = useState<TabId>("inbox");
  const [inbox, setInbox] = useState<InboxItem[]>([]);
  const [error, setError] = useState("");

  const guard = useCallback(async (fn: () => Promise<void>) => {
    setError("");
    try { await fn(); } catch (e) { setError(errorMessage(e) || t("collab.error.generic")); }
  }, [t]);

  const loadInbox = useCallback(() => guard(async () => {
    const r = await api<{ items: InboxItem[]; unread: number }>("GET", "/api/inbox?limit=100");
    setInbox(r.items);
    onUnread?.(r.unread);
  }), [guard, onUnread]);
  useEffect(() => { void loadInbox(); }, [loadInbox]);

  const unread = unreadCount(inbox);
  return (
    <div className="co">
      <h2 className="co-title">{t("collab.title")}</h2>
      {error && <p className="co-error" role="alert">{error}</p>}
      <Tabs
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        label={t("collab.title")}
        tabs={[
          { id: "inbox", label: t("collab.tab.inbox"), badge: unread > 0 ? <Badge tone="accent">{unread}</Badge> : undefined },
          { id: "folders", label: t("collab.tab.folders") },
          { id: "requests", label: t("collab.tab.requests") },
          { id: "skills", label: t("collab.tab.skills") },
        ]}
      >
        {tab === "inbox" && (
          <InboxPane items={inbox} guard={guard} reload={loadInbox} goTab={setTab} onOpenInVault={onOpenInVault} />
        )}
        {tab === "folders" && <FoldersPane guard={guard} onOpenInVault={onOpenInVault} />}
        {tab === "requests" && <RequestsPane guard={guard} reloadInbox={loadInbox} />}
        {tab === "skills" && <SkillsPane guard={guard} />}
      </Tabs>
    </div>
  );
}

type Guard = (fn: () => Promise<void>) => Promise<void>;

function InboxPane({ items, guard, reload, goTab, onOpenInVault }: {
  items: InboxItem[]; guard: Guard; reload: () => Promise<void>;
  goTab: (t: TabId) => void; onOpenInVault: (p: string) => void;
}) {
  const { t } = useT();
  const open = (it: InboxItem) => guard(async () => {
    if (!it.read_at) await api("POST", "/api/inbox/read", { ids: [it.id] });
    const target = inboxTarget(it);
    if (target.vaultPath) onOpenInVault(target.vaultPath);
    else if (target.tab !== "none") goTab(target.tab);
    await reload();
  });
  if (!items.length) return <EmptyState message={t("collab.inbox.empty")} />;
  return (
    <div>
      <div className="co-actions">
        <Button variant="ghost" size="compact" onClick={() => guard(async () => { await api("POST", "/api/inbox/read", {}); await reload(); })}>
          {t("collab.inbox.markAll")}
        </Button>
      </div>
      <ul className="co-list">
        {items.map((it) => (
          <li key={it.id} className={`co-row ${it.read_at ? "" : "co-unread"}`}>
            <Badge tone={it.read_at ? undefined : "accent"}>{t(`collab.inbox.kind.${inboxKindKey(it.kind)}` as I18nKey)}</Badge>
            <span className="co-grow">{it.title}</span>
            <time className="muted">{it.created_at.slice(0, 16).replace("T", " ")}</time>
            <Button size="compact" variant="secondary" onClick={() => open(it)}>
              {inboxTarget(it).vaultPath ? t("collab.inbox.openVault") : t("collab.inbox.review")}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function RoleSelect({ value, onChange }: { value: Role; onChange: (r: Role) => void }) {
  const { t } = useT();
  return (
    <select value={value} onChange={(e) => onChange(e.target.value as Role)}>
      {ROLES.map((r) => <option key={r} value={r}>{t(`collab.role.${r}` as I18nKey)}</option>)}
    </select>
  );
}

function FoldersPane({ guard, onOpenInVault }: { guard: Guard; onOpenInVault: (p: string) => void }) {
  const { t } = useT();
  const [folders, setFolders] = useState<Folder[]>([]);
  const [name, setName] = useState("");
  const [sel, setSel] = useState<FolderDetail | null>(null);
  const [subj, setSubj] = useState<"user" | "group" | "*">("user");
  const [subjId, setSubjId] = useState("");
  const [role, setRole] = useState<Role>("editor");
  const [confirm, setConfirm] = useState("");

  const load = useCallback(() => guard(async () => setFolders(await api<Folder[]>("GET", "/api/shared-folders"))), [guard]);
  useEffect(() => { void load(); }, [load]);
  const pick = (f: Folder) => guard(async () => { setConfirm(""); setSel(await api<FolderDetail>("GET", `/api/shared-folders/${f.id}`)); });

  const grant = () => sel && guard(async () => {
    await api("PUT", `/api/shared-folders/${sel.id}/grants`, {
      subject_type: subj, subject_id: subj === "*" ? "*" : subjId.trim(), role,
    });
    setSubjId("");
    setSel(await api<FolderDetail>("GET", `/api/shared-folders/${sel.id}`));
  });
  const revoke = (g: Grant) => sel && guard(async () => {
    await api("DELETE", `/api/shared-folders/${sel.id}/grants/${g.subject_type}/${encodeURIComponent(g.subject_id)}`);
    setSel(await api<FolderDetail>("GET", `/api/shared-folders/${sel.id}`));
  });
  const remove = () => sel && guard(async () => {
    await api("DELETE", `/api/shared-folders/${sel.id}?confirm=${encodeURIComponent(sel.name)}`);
    setSel(null); await load();
  });

  return (
    <div className="co-cols">
      <div>
        <p className="muted">{t("collab.folders.hint")}</p>
        <form className="co-inline" onSubmit={(e) => { e.preventDefault(); if (validFolderName(name)) void guard(async () => { await api("POST", "/api/shared-folders", { name: name.trim() }); setName(""); await load(); }); }}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("collab.folders.namePh")} aria-label={t("collab.folders.namePh")} />
          <Button type="submit" variant="primary" size="compact" disabled={!validFolderName(name)}>{t("collab.folders.create")}</Button>
        </form>
        {name && !validFolderName(name) && <p className="co-error">{t("collab.folders.invalidName")}</p>}
        {!folders.length ? <EmptyState message={t("collab.folders.empty")} /> : (
          <ul className="co-list">
            {folders.map((f) => (
              <li key={f.id} className={`co-row ${sel?.id === f.id ? "co-active" : ""}`}>
                <button className="co-link co-grow" onClick={() => pick(f)}>{f.name}</button>
                <Badge>{t(`collab.role.${f.role}` as I18nKey)}</Badge>
              </li>
            ))}
          </ul>
        )}
      </div>
      {sel && (
        <div className="co-detail">
          <h3>{sel.name}</h3>
          <Button size="compact" variant="secondary" onClick={() => onOpenInVault(sharedPath(sel.name))}>{t("collab.folders.open")}</Button>
          {sel.grants && (
            <>
              <h4>{t("collab.folders.members")}</h4>
              <ul className="co-list">
                {sel.grants.map((g) => (
                  <li key={`${g.subject_type}:${g.subject_id}`} className="co-row">
                    <span className="co-grow">{g.subject_type === "*" ? t("collab.folders.subjectAll") : `${g.subject_type}: ${g.subject_id}`}</span>
                    <Badge>{t(`collab.role.${g.role}` as I18nKey)}</Badge>
                    {canManage(sel.role) && <Button size="compact" variant="ghost" onClick={() => revoke(g)}>{t("collab.folders.revoke")}</Button>}
                  </li>
                ))}
              </ul>
              <h4>{t("collab.folders.addTitle")}</h4>
              <div className="co-inline">
                <select value={subj} onChange={(e) => setSubj(e.target.value as "user" | "group" | "*")}>
                  <option value="user">{t("collab.folders.subjectUser")}</option>
                  <option value="group">{t("collab.folders.subjectGroup")}</option>
                  <option value="*">{t("collab.folders.subjectAll")}</option>
                </select>
                {subj !== "*" && <input value={subjId} onChange={(e) => setSubjId(e.target.value)} placeholder={t("collab.folders.subjectId")} aria-label={t("collab.folders.subjectId")} />}
                <RoleSelect value={role} onChange={setRole} />
                <Button size="compact" variant="primary" disabled={subj !== "*" && !subjId.trim()} onClick={grant}>{t("collab.folders.grant")}</Button>
              </div>
            </>
          )}
          {canManage(sel.role) && (
            <div className="co-danger">
              <p className="muted">{t("collab.folders.deleteConfirm")}</p>
              <div className="co-inline">
                <input value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-label={t("collab.folders.deleteConfirm")} />
                <Button size="compact" variant="destructive" disabled={confirm !== sel.name} onClick={remove}>{t("collab.folders.delete")}</Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function RequestsPane({ guard, reloadInbox }: { guard: Guard; reloadInbox: () => Promise<void> }) {
  const { t } = useT();
  const [incoming, setIncoming] = useState<Req[]>([]);
  const [mine, setMine] = useState<Req[]>([]);
  const [roles, setRoles] = useState<Record<string, Role>>({});
  const [name, setName] = useState("");
  const [askRole, setAskRole] = useState<Role>("editor");
  const [sent, setSent] = useState(false);

  const load = useCallback(() => guard(async () => {
    setIncoming(await api<Req[]>("GET", "/api/shared-access-requests?scope=incoming&status=pending"));
    setMine(await api<Req[]>("GET", "/api/shared-access-requests?scope=mine&status="));
  }), [guard]);
  useEffect(() => { void load(); }, [load]);

  const decide = (r: Req, approve: boolean) => guard(async () => {
    await api("POST", `/api/shared-access-requests/${r.id}/decide`, { approve, role: roles[r.id] ?? r.role });
    await load(); await reloadInbox();
  });
  const ask = () => guard(async () => {
    await api("POST", "/api/shared-access-requests", { name: name.trim(), role: askRole });
    setName(""); setSent(true); await load();
  });

  return (
    <div className="co-cols">
      <div>
        <h3>{t("collab.requests.incoming")}</h3>
        {!incoming.length ? <EmptyState message={t("collab.requests.empty")} /> : (
          <ul className="co-list">
            {incoming.map((r) => (
              <li key={r.id} className="co-row co-wrap">
                <span className="co-grow"><strong>{r.requester_email}</strong> → {r.folder_name}{r.note ? ` — ${r.note}` : ""}</span>
                <span className="muted">{t("collab.requests.asRole")}</span>
                <RoleSelect value={roles[r.id] ?? r.role} onChange={(v) => setRoles({ ...roles, [r.id]: v })} />
                <Button size="compact" variant="primary" onClick={() => decide(r, true)}>{t("collab.requests.approve")}</Button>
                <Button size="compact" variant="ghost" onClick={() => decide(r, false)}>{t("collab.requests.deny")}</Button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h3>{t("collab.requests.askTitle")}</h3>
        <form className="co-inline" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void ask(); }}>
          <input value={name} onChange={(e) => { setName(e.target.value); setSent(false); }} placeholder={t("collab.requests.askName")} aria-label={t("collab.requests.askName")} />
          <RoleSelect value={askRole} onChange={setAskRole} />
          <Button type="submit" size="compact" variant="primary" disabled={!name.trim()}>{t("collab.requests.askSend")}</Button>
        </form>
        {sent && <p className="muted" role="status">{t("collab.requests.sent")}</p>}
        <h3>{t("collab.requests.mine")}</h3>
        {!mine.length ? <EmptyState message={t("collab.requests.empty")} /> : (
          <ul className="co-list">
            {mine.map((r) => (
              <li key={r.id} className="co-row">
                <span className="co-grow">{r.folder_name} · {t(`collab.role.${r.role}` as I18nKey)}</span>
                <Badge tone={r.status === "approved" ? "success" : r.status === "denied" ? "danger" : "warning"}>
                  {t(`collab.requests.status.${r.status}` as I18nKey)}
                </Badge>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function SkillsPane({ guard }: { guard: Guard }) {
  const { t } = useT();
  const [data, setData] = useState<SkillsResp>({ mine: [], shared_with_me: [] });
  const [name, setName] = useState("");
  const [subj, setSubj] = useState<"user" | "group" | "*">("group");
  const [subjId, setSubjId] = useState("");
  const [fix, setFix] = useState(true);
  const [report, setReport] = useState<Record<string, FolderAccess[]>>({});

  const load = useCallback(() => guard(async () => setData(await api<SkillsResp>("GET", "/api/shared-skills"))), [guard]);
  useEffect(() => { void load(); }, [load]);

  const share = (s: MySkill) => guard(async () => {
    const r = await api<{ folder_access: FolderAccess[] }>("PUT", `/api/shared-skills/${s.id}/grants`, {
      subject_type: subj, subject_id: subj === "*" ? "*" : subjId.trim(), grant_folders: fix,
    });
    setReport({ ...report, [s.id]: r.folder_access });
    await load();
  });

  return (
    <div className="co-cols">
      <div>
        <p className="muted">{t("collab.skills.note")}</p>
        <form className="co-inline" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void guard(async () => { await api("POST", "/api/shared-skills", { name: name.trim() }); setName(""); await load(); }); }}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("collab.skills.namePh")} aria-label={t("collab.skills.namePh")} />
          <Button type="submit" size="compact" variant="primary" disabled={!name.trim()}>{t("collab.skills.share")}</Button>
        </form>
        <h3>{t("collab.skills.mine")}</h3>
        {!data.mine.length ? <EmptyState message={t("collab.skills.empty")} /> : (
          <ul className="co-list">
            {data.mine.map((s) => (
              <li key={s.id} className="co-card">
                <div className="co-row"><strong className="co-grow">{s.name}</strong>
                  <Button size="compact" variant="ghost" onClick={() => guard(async () => { await api("DELETE", `/api/shared-skills/${s.id}`); await load(); })}>{t("collab.skills.unshare")}</Button>
                </div>
                {s.folders.length > 0 && <p className="muted">{t("collab.skills.needs")}: {s.folders.map((f) => `${sharedPath(f.name)} (${t(`collab.role.${f.role}` as I18nKey)})`).join(", ")}</p>}
                <div className="co-inline">
                  <select value={subj} onChange={(e) => setSubj(e.target.value as "user" | "group" | "*")}>
                    <option value="group">{t("collab.folders.subjectGroup")}</option>
                    <option value="user">{t("collab.folders.subjectUser")}</option>
                    <option value="*">{t("collab.folders.subjectAll")}</option>
                  </select>
                  {subj !== "*" && <input value={subjId} onChange={(e) => setSubjId(e.target.value)} placeholder={t("collab.folders.subjectId")} aria-label={t("collab.folders.subjectId")} />}
                  <label className="co-check"><input type="checkbox" checked={fix} onChange={(e) => setFix(e.target.checked)} />{t("collab.skills.grantFolders")}</label>
                  <Button size="compact" variant="primary" disabled={subj !== "*" && !subjId.trim()} onClick={() => share(s)}>{t("collab.folders.grant")}</Button>
                </div>
                {pendingAccess(report[s.id] ?? []).map((r) => (
                  <p key={r.folder} className="co-error">{r.folder}: {t(`collab.skills.access.${r.status}` as I18nKey)} {r.users.join(", ")}</p>
                ))}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h3>{t("collab.skills.withMe")}</h3>
        {!data.shared_with_me.length ? <EmptyState message={t("collab.skills.empty")} /> : (
          <ul className="co-list">
            {data.shared_with_me.map((s) => (
              <li key={`${s.owner}:${s.name}`} className="co-row">
                <strong className="co-grow">{s.name}</strong><span className="muted">{t("collab.skills.owner", { owner: s.owner })}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
