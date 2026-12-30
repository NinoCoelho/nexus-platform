// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Overview: what needs a decision first (access requests, answered right here), then my work and
// board indicators (OverviewPane), then the recent activity (limited; a click opens its details).

import { useCallback, useEffect, useState } from "react";
import { Check, X } from "lucide-react";
import { api } from "../../api";
import { useT } from "../../i18n";
import { Button } from "../Button";
import OverviewPane from "./OverviewPane";
import ActivityFeed from "./ActivityFeed";
import { inboxKindKey, type InboxItem, type Role } from "./model";
import { Avatar, Empty, PaneIntro, RoleSelect, type Guard } from "./parts";

export type Req = {
  id: string; folder_id: string; folder_name: string; requester_email: string; role: Role;
  note: string; status: "pending" | "approved" | "denied";
};
export type TabId = "inbox" | "folders" | "skills" | "team" | "runs";

export default function InboxPane({ items, unread, guard, reload, goTab, openFolder, onOpenInVault, me = "" }: {
  items: InboxItem[];
  /** Server total, the same number the menu and the tab show. */
  unread: number; guard: Guard; reload: () => Promise<void>;
  goTab: (t: TabId) => void; openFolder: (id: string) => void; onOpenInVault: (p: string) => void; me?: string;
}) {
  const { t } = useT();
  const [pending, setPending] = useState<Req[]>([]);
  const [roles, setRoles] = useState<Record<string, Role>>({});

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
  // Pending requests are the cards below; everything else is the activity feed.
  const hasNews = items.some((i) => inboxKindKey(i.kind) !== "request");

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

      {!hasNews && pending.length === 0 && (
        <Empty title={t("collab.inbox.emptyTitle")} text={t("collab.inbox.emptyText")}
          action={<Button size="compact" variant="secondary" onClick={() => goTab("folders")}>{t("collab.inbox.goFolders")}</Button>} />
      )}

      <ActivityFeed version={newest} unread={unread} guard={guard} reload={reload}
        goTab={goTab} openFolder={openFolder} onOpenInVault={onOpenInVault} />
    </div>
  );
}
