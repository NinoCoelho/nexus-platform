// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Activity: what other people did that concerns me. Filtered, searched and paged on the server.

import { useCallback, useEffect, useRef, useState } from "react";
import { FolderOpen, Mail, MailOpen } from "lucide-react";
import { api } from "../../api";
import { fmtDate, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import CardOpener from "./CardOpener";
import {
  activityQuery, dayOf, FEED_FILTERS, groupByDay, inboxKindKey, inboxTarget,
  type FeedFilter, type InboxItem,
} from "./model";
import { Avatar, PaneIntro, When, type Guard } from "./parts";
import type { TabId } from "./InboxPane";

const PAGE = 30;

export default function ActivityFeed({ version, unread, guard, reload, goTab, openFolder, onOpenInVault }: {
  /** Changes when something new arrived. */
  version: number;
  unread: number; guard: Guard; reload: () => Promise<void>;
  goTab: (t: TabId) => void; openFolder: (id: string) => void; onOpenInVault: (p: string) => void;
}) {
  const { t } = useT();
  const [items, setItems] = useState<InboxItem[]>([]);
  const [filter, setFilter] = useState<FeedFilter>("all");
  const [q, setQ] = useState("");
  const [more, setMore] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [detail, setDetail] = useState<InboxItem | null>(null);
  const [card, setCard] = useState<{ path: string; id: string } | null>(null);
  const [gone, setGone] = useState(false);
  const size = useRef(PAGE);
  const seq = useRef(0); // a slower, older answer must not overwrite a newer one

  const load = useCallback((before?: number) => guard(async () => {
    const mine = ++seq.current;
    const limit = before ? PAGE : size.current;
    const r = await api<{ items: InboxItem[] }>("GET", `/api/inbox?${activityQuery(filter, q, limit, before)}`);
    if (mine !== seq.current) return;
    setItems((cur) => {
      const next = before ? [...cur, ...r.items] : r.items;
      size.current = Math.min(200, Math.max(PAGE, next.length));
      return next;
    });
    setMore(r.items.length === limit);
    setLoaded(true);
  }), [guard, filter, q]);

  useEffect(() => { size.current = PAGE; }, [filter, q]);
  useEffect(() => {
    const id = window.setTimeout(() => void load(), q ? 250 : 0);
    return () => window.clearTimeout(id);
  }, [load, version, q]);

  const setRead = (ids: number[] | undefined, read: boolean) => guard(async () => {
    await api("POST", `/api/inbox/${read ? "read" : "unread"}`, ids ? { ids } : {});
    await load();
    await reload();
  });

  const open = (it: InboxItem) => {
    setDetail(null);
    setGone(false);
    if (!it.read_at) void setRead([it.id], true);
    const target = inboxTarget(it);
    if (target.card) setCard(target.card);
    else if (target.vaultPath) onOpenInVault(target.vaultPath);
    else if (target.folderId) openFolder(target.folderId);
    else if (target.tab !== "none") goTab(target.tab);
  };
  const showDetail = (it: InboxItem) => {
    setDetail(it);
    if (!it.read_at) void setRead([it.id], true);
  };

  const canOpen = (it: InboxItem) => {
    const x = inboxTarget(it);
    return Boolean(x.card || x.vaultPath || x.folderId) || x.tab !== "none";
  };
  const openLabel = (it: InboxItem) => {
    const x = inboxTarget(it);
    return x.card ? t("collab.inbox.openCard")
      : x.vaultPath ? <><FolderOpen size={14} /> {t("collab.inbox.openVault")}</> : t("collab.inbox.view");
  };
  const due = (it: InboxItem) => dayOf(typeof it.ref.due === "string" ? it.ref.due : null);
  const today = new Date();
  const groups = groupByDay(items, today);
  const searching = Boolean(q.trim()) || filter !== "all";

  if (loaded && !items.length && !searching && !unread) return null;

  return (
    <section aria-label={t("collab.inbox.activity")}>
      <PaneIntro
        title={t("collab.inbox.activity")}
        text={unread ? t("collab.inbox.unread", { n: unread }) : t("collab.inbox.allRead")}
        action={unread > 0 ? (
          <Button variant="ghost" size="compact" onClick={() => void setRead(undefined, true)}>{t("collab.inbox.markAll")}</Button>
        ) : undefined}
      />
      <div className="co-filters">
        <select className="co-role" value={filter} aria-label={t("collab.inbox.filter")}
          onChange={(e) => setFilter(e.target.value as FeedFilter)}>
          {FEED_FILTERS.map((f) => (
            <option key={f} value={f}>{f === "all" ? t("collab.inbox.filterAll") : t(`collab.inbox.kind.${f}` as I18nKey)}</option>
          ))}
        </select>
        <input className="input co-grow" type="search" value={q} onChange={(e) => setQ(e.target.value)}
          placeholder={t("collab.inbox.search")} aria-label={t("collab.inbox.search")} />
      </div>
      {gone && <p className="co-error" role="alert">{t("collab.inbox.gone")}</p>}
      {loaded && !items.length && <p className="co-sub">{t(searching ? "collab.inbox.noMatch" : "collab.inbox.emptyTitle")}</p>}
      {groups.map((g) => (
        <div key={g.day}>
          <h4 className="co-day">
            {g.label === "date" ? fmtDate(`${g.day}T12:00:00`) : t(`collab.inbox.${g.label}` as I18nKey)}
          </h4>
          <ul className="co-feed">
            {g.items.map((it) => (
              <li key={it.id} className={`co-feed-row ${it.read_at ? "" : "co-unread"}`}>
                <span className="co-dot" aria-hidden />
                {it.actor_email ? <Avatar label={it.actor_email} /> : null}
                <div className="co-grow">
                  <button type="button" className="co-link" onClick={() => showDetail(it)}>
                    <span className="co-feed-title">{it.title}</span>
                  </button>
                  <p className="co-sub">
                    {t(`collab.inbox.kind.${inboxKindKey(it.kind)}` as I18nKey)} · <When iso={it.created_at} />
                    {due(it) ? ` · ${t("collab.overview.due", { date: due(it)! })}` : ""}
                  </p>
                </div>
                <Button size="compact" variant="ghost" onClick={() => void setRead([it.id], !it.read_at)}
                  aria-label={t(it.read_at ? "collab.inbox.markUnread" : "collab.inbox.markRead")}
                  title={t(it.read_at ? "collab.inbox.markUnread" : "collab.inbox.markRead")}>
                  {it.read_at ? <Mail size={14} /> : <MailOpen size={14} />}
                </Button>
                {canOpen(it) && <Button size="compact" variant="secondary" onClick={() => open(it)}>{openLabel(it)}</Button>}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {more && (
        <Button variant="ghost" size="compact" onClick={() => void load(items[items.length - 1]?.id)}>{t("collab.inbox.loadMore")}</Button>
      )}

      {card && (
        <CardOpener path={card.path} cardId={card.id} onClose={() => setCard(null)}
          onMissing={() => { setCard(null); setGone(true); }} />
      )}
      {detail && (
        <Dialog open title={t(`collab.inbox.kind.${inboxKindKey(detail.kind)}` as I18nKey)} onClose={() => setDetail(null)} actions={
          <>
            <Button variant="ghost" onClick={() => setDetail(null)}>{t("collab.overview.close")}</Button>
            {canOpen(detail) && <Button variant="primary" onClick={() => open(detail)}>{openLabel(detail)}</Button>}
          </>
        }>
          <p className="co-feed-title">{detail.title}</p>
          {detail.body && <p className="co-sub">{detail.body}</p>}
          {detail.actor_email && <p className="co-sub">{t("collab.inbox.by", { who: detail.actor_email })}</p>}
          {due(detail) && <p className="co-sub">{t("collab.overview.due", { date: due(detail)! })}</p>}
          <p className="co-sub"><When iso={detail.created_at} /></p>
        </Dialog>
      )}
    </section>
  );
}
