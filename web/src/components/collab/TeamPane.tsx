// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Team: who has what on the boards I can already see, what got done this week, and what my
// bots ran on their own.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { useT } from "../../i18n";
import { Button } from "../Button";
import { kanban, type CardHit } from "../kanban/api";
import { useNotifications } from "../notifications/NotificationsProvider";
import CardOpener from "./CardOpener";
import { teamRows, type TeamCard } from "./model";
import { Avatar, Empty, PaneIntro, When, type Guard } from "./parts";

const LIMIT = 500;
const RUNS = 10;

type Run = { id: string; title: string; updated_at: number; bot: string };

export default function TeamPane({ guard }: { guard: Guard }) {
  const { t } = useT();
  const { peekSession } = useNotifications();
  const [data, setData] = useState<{ open: CardHit[]; done: CardHit[] } | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [who, setWho] = useState<string | null>(null);
  const [card, setCard] = useState<{ path: string; id: string } | null>(null);
  const [gone, setGone] = useState(false);
  const since = useRef(new Date(Date.now() - 7 * 86400_000).toISOString().slice(0, 19) + "Z");

  const load = useCallback(() => guard(async () => {
    const [open, done] = await Promise.all([
      kanban.queryCards({ completed: false, limit: LIMIT }),
      kanban.queryCards({ completed: true, completed_after: since.current, limit: LIMIT }),
    ]);
    setData({ open, done });
  }), [guard]);
  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    // Extra information: a bot that cannot be read must not break the team numbers.
    void (async () => {
      const bots = await api<{ id: string; handle?: string; name?: string; kind?: string }[]>("GET", "/api/bots")
        .catch(() => []);
      const all = await Promise.all(bots.filter((b) => b.kind !== "main").slice(0, 20).map((b) =>
        api<{ id: string; title: string; updated_at: number }[]>("GET", `/api/bots/${encodeURIComponent(b.id)}/activity?limit=${RUNS}`)
          .then((rows) => rows.map((r) => ({ ...r, bot: b.handle || b.name || b.id })))
          .catch(() => [] as Run[])));
      setRuns(all.flat().sort((a, b) => b.updated_at - a.updated_at).slice(0, RUNS));
    })();
  }, []);

  if (!data) return <p className="co-hint">{t("common.loading")}</p>;
  const today = new Date().toLocaleDateString("en-CA");
  const rows = teamRows(data.open, data.done, today);
  const partial = data.open.length >= LIMIT || data.done.length >= LIMIT;
  const list = (title: string, cards: TeamCard[]) => cards.length > 0 && (
    <>
      <h4 className="co-day">{title}</h4>
      <ul className="co-feed">
        {cards.map((c) => (
          <li key={`${c.path}:${c.id}`} className="co-feed-row">
            <div className="co-grow">
              <button type="button" className="co-link" onClick={() => { setGone(false); setCard(c); }}>
                <span className="co-feed-title">{c.title}</span>
              </button>
              <p className="co-sub">
                {c.board}
                {c.due && <span className={c.late ? "co-late" : ""}> · {t("collab.overview.due", { date: c.due })}</span>}
              </p>
            </div>
          </li>
        ))}
      </ul>
    </>
  );

  return (
    <div className="co-stack">
      <section aria-label={t("collab.team.title")}>
        <PaneIntro title={t("collab.team.title")} text={t("collab.team.hint")} />
        {partial && <p className="co-hint">{t("collab.team.partial", { n: LIMIT })}</p>}
        {gone && <p className="co-error" role="alert">{t("collab.inbox.gone")}</p>}
        {!rows.length && <Empty title={t("collab.team.emptyTitle")} text={t("collab.team.emptyText")} />}
        <ul className="co-team">
          {rows.map((r) => (
            <li key={r.who || "-"} className="co-card">
              <button type="button" className="co-team-head" aria-expanded={who === r.who}
                onClick={() => setWho(who === r.who ? null : r.who)}>
                <Avatar label={r.who || "?"} />
                <strong className="co-grow">{r.who || t("collab.team.unassigned")}</strong>
                <span className="co-sub">{t("collab.team.open", { n: r.open.length })}</span>
                <span className={`co-sub${r.overdue ? " co-late" : ""}`}>{t("collab.team.overdue", { n: r.overdue })}</span>
                <span className="co-sub">{t("collab.team.done", { n: r.done.length })}</span>
              </button>
              {who === r.who && <div>{list(t("collab.team.openTitle"), r.open)}{list(t("collab.team.doneTitle"), r.done)}</div>}
            </li>
          ))}
        </ul>
      </section>

      {runs.length > 0 && (
        <section aria-label={t("collab.team.runs")}>
          <PaneIntro title={t("collab.team.runs")} text={t("collab.team.runsHint")} />
          <ul className="co-feed">
            {runs.map((r) => (
              <li key={r.id} className="co-feed-row">
                <div className="co-grow">
                  <p className="co-feed-title">{r.title}</p>
                  <p className="co-sub">@{r.bot} · <When iso={new Date(r.updated_at * 1000).toISOString()} /></p>
                </div>
                <Button size="compact" variant="secondary" onClick={() => peekSession(r.id)}>{t("collab.inbox.view")}</Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {card && (
        <CardOpener path={card.path} cardId={card.id} onClose={() => setCard(null)} onChanged={() => void load()}
          onMissing={() => { setCard(null); setGone(true); }} />
      )}
    </div>
  );
}
