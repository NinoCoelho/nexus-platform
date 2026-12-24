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
  dueReminders, freshItems, pendingItems, type DueSeen, type InboxItem, type News,
} from "../components/collab/model";
import { kanban } from "../components/kanban/api";
import { notify } from "../components/notifications/notify";
import { t } from "../i18n";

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

export function useCollabNews(signedIn: boolean, me: string, open: () => void) {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [due, setDue] = useState<News[]>([]);
  const last = useRef<number | null>(null);
  const openRef = useRef(open);
  openRef.current = open;

  const poll = useCallback(() => {
    api<{ items: InboxItem[]; unread: number }>("GET", "/api/inbox?limit=20")
      .then((r) => {
        // Same answer, same array: the shell must not re-render every poll for nothing.
        setItems((cur) => (sameItems(cur, r.items) ? cur : r.items));
        setUnread(r.unread);
        // The first answer only sets the mark: what piled up while away is not announced.
        const fresh = last.current === null ? [] : freshItems(r.items, last.current);
        last.current = Math.max(last.current ?? 0, r.items[0]?.id ?? 0);
        if (fresh.length === 1) notify(fresh[0].title, fresh[0].body, () => openRef.current());
        else if (fresh.length > 1) notify(t("collab.news.many", { n: fresh.length }), fresh[0].title, () => openRef.current());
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
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.clearInterval(id);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
      last.current = null;
      setItems([]);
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
    ...items.filter((i) => !i.read_at).map((i): News => ({
      key: `i:${i.id}`, at: Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(i.created_at) ? i.created_at : `${i.created_at}Z`) || 0,
      title: i.title, label: t("collab.title"),
    })),
    ...due,
  ];
  return { news, unread, setUnread, newest: items[0]?.id ?? 0 };
}
