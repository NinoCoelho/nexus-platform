// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// What is new for me in Collaboration: the inbox (polled, the gateway has no live channel)
// and my cards/events that are due, both fed to the bell and the desktop notices.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import * as cal from "../components/calendar/api";
import {
  bellItems, dueReminders, freshItems, isNotice, mergeInbox, newsKey, NOTICE_KINDS, noticeSession, pendingItems,
  unreadByBot, type DueSeen, type InboxItem, type News,
} from "../components/collab/model";
import { NOTICES_EVENT, openChatSession } from "../components/collab/openChat";
import { kanban } from "../components/kanban/api";
import { notify } from "../components/notifications/notify";
import { t, type I18nKey } from "../i18n";

const INBOX_EVERY = 30_000;
const DUE_EVERY = 10 * 60_000;
const DUE_KEY = "nxp-due-seen";

const localDay = (d = new Date()): string =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

const readSeen = (): DueSeen => {
  try {
    return JSON.parse(localStorage.getItem(DUE_KEY) ?? "") as DueSeen;
  } catch {
    return { day: "", at: {} };
  }
};

const sameItems = (a: InboxItem[], b: InboxItem[]): boolean =>
  a.length === b.length && a.every((x, i) => x.id === b[i].id && x.read_at === b[i].read_at);

export function useCollabNews(signedIn: boolean, me: string, open: (sessionId?: string) => void) {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [notices, setNotices] = useState<InboxItem[]>([]);
  const [due, setDue] = useState<News[]>([]);
  const last = useRef<number | null>(null);
  const openRef = useRef(open);
  openRef.current = open;

  const poll = useCallback(() => {
    Promise.all([
      api<{ items: InboxItem[]; unread: number }>("GET", "/api/inbox?limit=20"),
      api<{ items: InboxItem[] }>("GET", `/api/inbox?unread=true&limit=100&kind=${NOTICE_KINDS.join(",")}`),
    ])
      .then(([r, n]) => {
        // The conversation on screen is being read: its notices do not count.
        const openSid = document.visibilityState === "visible" ? openChatSession() : null;
        const reading = (i: InboxItem) => !!openSid && noticeSession(i) === openSid;
        const pending = n.items.filter((i) => !i.read_at && !reading(i));
        const read = n.items.filter((i) => !i.read_at && reading(i)).length;
        if (read) void api("POST", "/api/inbox/read", { session_id: openSid }).catch(() => undefined);
        const page = r.items.filter((i) => !reading(i));
        // Same answer, same array: the shell must not re-render every poll for nothing.
        setItems((cur) => (sameItems(cur, page) ? cur : page));
        setNotices((cur) => (sameItems(cur, pending) ? cur : pending));
        setUnread(Math.max(0, r.unread - read));
        // The first answer only sets the mark: what piled up while away is not announced.
        // Questions have their own desktop notice.
        const fresh = last.current === null ? [] : freshItems(page, last.current).filter((i) => i.kind !== "hitl");
        last.current = Math.max(last.current ?? 0, r.items[0]?.id ?? 0);
        const go = () => openRef.current((fresh[0] && noticeSession(fresh[0])) || undefined);
        if (fresh.length === 1) notify(fresh[0].title, fresh[0].body, go);
        else if (fresh.length > 1) notify(t("collab.news.many", { n: fresh.length }), fresh[0].title, go);
      })
      .catch(() => undefined);
  }, []);

  const checkDue = useCallback(async () => {
    const from = new Date(Date.now() - 14 * 86400_000).toISOString();
    const to = new Date(Date.now() + 2 * 86400_000).toISOString();
    const [cards, events] = await Promise.all([
      kanban.queryCards({ assignee: me, completed: false, limit: 100 }).catch(() => []),
      cal.pendingEventsFor(me, from, to).catch(() => []),
    ]);
    const today = localDay();
    const res = dueReminders(pendingItems(cards, events, today), today, readSeen(), Date.now());
    localStorage.setItem(DUE_KEY, JSON.stringify(res.seen));
    const lines = res.all.map((r) => ({
      key: r.key, at: r.at, title: r.title,
      label: t(r.late ? "collab.news.overdue" : "collab.news.dueToday"),
    }));
    setDue((cur) => (JSON.stringify(cur) === JSON.stringify(lines) ? cur : lines));
    if (res.fresh.length) {
      notify(t("collab.news.due", { n: res.fresh.length }), res.fresh.map((r) => r.title).join(", "), () => openRef.current());
    }
  }, [me]);

  useEffect(() => {
    if (!signedIn) return;
    poll();
    const onFocus = () => { if (document.visibilityState === "visible") poll(); };
    const id = window.setInterval(poll, INBOX_EVERY);
    window.addEventListener("focus", onFocus);
    window.addEventListener(NOTICES_EVENT, poll);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.clearInterval(id);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener(NOTICES_EVENT, poll);
      document.removeEventListener("visibilitychange", onFocus);
      last.current = null;
      setItems([]);
      setNotices([]);
      setUnread(0);
      setDue([]);
    };
  }, [signedIn, poll]);

  useEffect(() => {
    if (!signedIn || !me) return;
    void checkDue();
    const id = window.setInterval(() => void checkDue(), DUE_EVERY);
    return () => window.clearInterval(id);
  }, [signedIn, me, checkDue]);

  const news: News[] = [
    ...bellItems(mergeInbox(items, notices)).map((i): News => ({
      key: `i:${i.id}`, at: Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(i.created_at) ? i.created_at : `${i.created_at}Z`) || 0,
      title: i.title, id: i.id, notice: isNotice(i), sessionId: noticeSession(i) || undefined,
      label: isNotice(i) ? t(`collab.news.${newsKey(i.kind)}` as I18nKey) : t("collab.title"),
    })),
    ...due,
  ];
  const markRead = useCallback((id: number) => {
    void api("POST", "/api/inbox/read", { ids: [id] }).then(poll).catch(() => undefined);
  }, [poll]);
  return {
    news, setUnread, markRead, botUnread: unreadByBot(notices),
    // Bot notices are not collaboration: they are counted on the bell and on each bot.
    unread: Math.max(0, unread - notices.length), newest: items[0]?.id ?? 0,
  };
}
