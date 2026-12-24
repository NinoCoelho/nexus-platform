// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Overview: what needs a decision first (access requests, answered right here), then my work and
// board indicators (OverviewPane), then the recent activity (limited; a click opens its details).

import { useCallback, useEffect, useState } from "react";
import { Check, FolderOpen, X } from "lucide-react";
import { api } from "../../api";
import { useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import OverviewPane from "./OverviewPane";
import { activityFeed, inboxKindKey, inboxTarget, limitRows, type InboxItem, type Role } from "./model";
import { Avatar, Empty, PaneIntro, RoleSelect, When, type Guard } from "./parts";

export type Req = {
  id: string; folder_id: string; folder_name: string; requester_email: string; role: Role;
  note: string; status: "pending" | "approved" | "denied";
};
export type TabId = "inbox" | "folders" | "skills";

const ACTIVITY_LIMIT = 10;

export default function InboxPane({ items, unread, guard, reload, goTab, onOpenInVault, me = "" }: {
  items: InboxItem[];
  /** Server total, the same number the menu and the tab show. */
  unread: number; guard: Guard; reload: () => Promise<void>;
  goTab: (t: TabId) => void; onOpenInVault: (p: string) => void; me?: string;
}) {
  const { t } = useT();
  const [pending, setPending] = useState<Req[]>([]);
  const [roles, setRoles] = useState<Record<string, Role>>({});
  const [showAll, setShowAll] = useState(false);
  const [detail, setDetail] = useState<InboxItem | null>(null);

  // Newest id, not the length: the list stays at the page size once it is full.
  const newest = items[0]?.id ?? 0;

  const loadPending = useCallback(() => guard(async () => {
    setPending(await api<Req[]>("GET", "/api/shared-access-requests?scope=incoming&status=pending"));
  }), [guard]);
  useEffect(() => { void loadPending(); }, [loadPending, newest]);

  const decide = (r: Req, approve: boolean) => guard(async () => {
    await api("POST", `/api/shared-access-requests/${r.id}/decide`, { approve, role: roles[r.id] ?? r.role });
    const ids = items.filter((i) => String(i.ref.request_id ?? "") === r.id && !i.read_at).map((i) => i.id);
    if (ids.length) await api("POST", "/api/inbox/read", { ids });
    await loadPending();
    await reload();
  });
  const open = (it: InboxItem) => guard(async () => {
    if (!it.read_at) await api("POST", "/api/inbox/read", { ids: [it.id] });
    const target = inboxTarget(it);
    if (target.vaultPath) onOpenInVault(target.vaultPath);
    else if (target.tab !== "none") goTab(target.tab);
    await reload();
  });

  // Pending requests are the cards above; answered ones are history, not news.
  const feedAll = activityFeed(items);
  const { shown: feed, hidden } = limitRows(feedAll, showAll ? feedAll.length : ACTIVITY_LIMIT);
  const openDetail = (it: InboxItem) => {
    setDetail(it);
    if (!it.read_at) void guard(async () => { await api("POST", "/api/inbox/read", { ids: [it.id] }); await reload(); });
  };

  return (
    <div className="co-stack">
      {pending.length > 0 && (
        <section aria-label={t("collab.inbox.decide")}>
          <PaneIntro title={t("collab.inbox.decide")} text={t("collab.inbox.decideHint")} />
          <ul className="co-cards">
            {pending.map((r) => (
              <li key={r.id} className="co-card co-decide">
                <div className="co-card-head">
                  <Avatar label={r.requester_email} />
                  <div className="co-grow">
                    <strong>{r.requester_email}</strong>
                    <p className="co-sub">{t("collab.inbox.wants", { folder: r.folder_name })}</p>
                    {r.note && <blockquote className="co-note">{r.note}</blockquote>}
                  </div>
                </div>
                <div className="co-card-actions">
                  <label className="co-field">
                    <span>{t("collab.requests.asRole")}</span>
                    <RoleSelect value={roles[r.id] ?? r.role} onChange={(v) => setRoles({ ...roles, [r.id]: v })} />
                  </label>
                  <Button size="compact" variant="primary" onClick={() => decide(r, true)}><Check size={14} /> {t("collab.requests.approve")}</Button>
                  <Button size="compact" variant="ghost" onClick={() => decide(r, false)}><X size={14} /> {t("collab.requests.deny")}</Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <OverviewPane me={me} guard={guard} onOpenInVault={onOpenInVault} version={newest} />

      {feedAll.length === 0 && pending.length === 0 && (
        <Empty title={t("collab.inbox.emptyTitle")} text={t("collab.inbox.emptyText")}
          action={<Button size="compact" variant="secondary" onClick={() => goTab("folders")}>{t("collab.inbox.goFolders")}</Button>} />
      )}

      {(feed.length > 0 || unread > 0) && (
        <section aria-label={t("collab.inbox.activity")}>
          <PaneIntro
            title={t("collab.inbox.activity")}
            text={unread ? t("collab.inbox.unread", { n: unread }) : t("collab.inbox.allRead")}
            action={unread > 0 ? (
              <Button variant="ghost" size="compact" onClick={() => guard(async () => { await api("POST", "/api/inbox/read", {}); await reload(); })}>
                {t("collab.inbox.markAll")}
              </Button>
            ) : undefined}
          />
          <ul className="co-feed">
            {feed.map((it) => {
              const target = inboxTarget(it);
              const clickable = Boolean(target.vaultPath) || target.tab !== "none";
              return (
                <li key={it.id} className={`co-feed-row ${it.read_at ? "" : "co-unread"}`}>
                  <span className="co-dot" aria-hidden />
                  <div className="co-grow">
                    <button type="button" className="co-link" onClick={() => openDetail(it)}>
                      <span className="co-feed-title">{it.title}</span>
                    </button>
                    <p className="co-sub">{t(`collab.inbox.kind.${inboxKindKey(it.kind)}` as I18nKey)} · <When iso={it.created_at} /></p>
                  </div>
                  {clickable ? (
                    <Button size="compact" variant="secondary" onClick={() => open(it)}>
                      {target.vaultPath ? <><FolderOpen size={14} /> {t("collab.inbox.openVault")}</> : t("collab.inbox.view")}
                    </Button>
                  ) : !it.read_at ? (
                    <Button size="compact" variant="ghost" onClick={() => open(it)}>{t("collab.inbox.markRead")}</Button>
                  ) : null}
                </li>
              );
            })}
          </ul>
          {hidden > 0 && (
            <Button variant="ghost" size="compact" onClick={() => setShowAll(true)}>{t("collab.overview.seeAll", { n: hidden })}</Button>
          )}
        </section>
      )}

      {detail && (
        <Dialog open title={t(`collab.inbox.kind.${inboxKindKey(detail.kind)}` as I18nKey)} onClose={() => setDetail(null)} actions={
          <>
            <Button variant="ghost" onClick={() => setDetail(null)}>{t("collab.overview.close")}</Button>
            {inboxTarget(detail).vaultPath && (
              <Button variant="primary" onClick={() => { onOpenInVault(inboxTarget(detail).vaultPath!); setDetail(null); }}>
                <FolderOpen size={14} /> {t("collab.inbox.openVault")}
              </Button>
            )}
          </>
        }>
          <p className="co-feed-title">{detail.title}</p>
          {detail.body && <p className="co-sub">{detail.body}</p>}
          <p className="co-sub"><When iso={detail.created_at} /></p>
        </Dialog>
      )}
    </div>
  );
}
