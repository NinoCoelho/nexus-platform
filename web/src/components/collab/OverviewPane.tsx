// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Overview: indicators, my pending work (cards + events, 4 quick actions each) and per-board
// column counts. Data is queried live from the worker; the inbox only feeds the activity log.

import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowRightLeft, Check, ExternalLink, Eye } from "lucide-react";
import { useT } from "../../i18n";
import { ApiError } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { CardDialog } from "../kanban/CardDialog";
import { kanban, type Board, type BoardSummary, type CardHit } from "../kanban/api";
import * as cal from "../calendar/api";
import { boardRows, isOverdue, limitRows, overviewKpis, pendingItems, type PendingItem } from "./model";
import type { Guard } from "./parts";

const PENDING_LIMIT = 8;
const BOARD_LIMIT = 6;
const localDay = (d = new Date()): string =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

type Props = {
  me: string; guard: Guard; onOpenInVault: (p: string) => void;
  /** Bumped by the parent when something elsewhere changed (e.g. inbox reload). */
  version: number;
};

export default function OverviewPane({ me, guard, onOpenInVault, version }: Props) {
  const { t } = useT();
  const [boards, setBoards] = useState<BoardSummary[]>([]);
  const [cards, setCards] = useState<CardHit[]>([]);
  const [events, setEvents] = useState<cal.CalendarEvent[]>([]);
  const [failed, setFailed] = useState(false);
  const [allPending, setAllPending] = useState(false);
  const [allBoards, setAllBoards] = useState(false);
  const [detail, setDetail] = useState<PendingItem | null>(null);
  const [cardCtx, setCardCtx] = useState<{ board: Board; hit: PendingItem } | null>(null);
  const [moveFor, setMoveFor] = useState<string | null>(null);
  const [lanesByBoard, setLanesByBoard] = useState<Record<string, Board["lanes"]>>({});

  const load = useCallback(() => guard(async () => {
    const from = new Date(Date.now() - 14 * 86400_000).toISOString();
    const to = new Date(Date.now() + 30 * 86400_000).toISOString();
    const res = await Promise.allSettled([
      kanban.listBoards(),
      me ? kanban.queryCards({ assignee: me, completed: false, limit: 100 }) : Promise.resolve([] as CardHit[]),
      me ? cal.pendingEventsFor(me, from, to) : Promise.resolve([] as cal.CalendarEvent[]),
    ]);
    const [b, c, e] = res;
    setBoards(b.status === "fulfilled" ? b.value : []);
    setCards(c.status === "fulfilled" ? c.value : []);
    setEvents(e.status === "fulfilled" ? e.value : []);
    // 403 means the feature is off for this user: nothing to show, not a failure.
    setFailed(res.some((r) => r.status === "rejected" && !(r.reason instanceof ApiError && r.reason.status === 403)));
  }), [guard, me]);
  useEffect(() => { void load(); }, [load, version]);

  const today = localDay();
  const pending = useMemo(() => pendingItems(cards, events, today), [cards, events, today]);
  const rows = useMemo(() => boardRows(boards), [boards]);
  const kpis = useMemo(() => overviewKpis(pending, rows, today), [pending, rows, today]);
  const shownPending = limitRows(pending, allPending ? pending.length : PENDING_LIMIT);
  const shownBoards = limitRows(rows, allBoards ? rows.length : BOARD_LIMIT);

  const complete = (it: PendingItem) => guard(async () => {
    if (it.kind === "card") await kanban.completeCard(it.path, it.id);
    else await cal.completeEvent(it.path, it.id, it.occurrence);
    setDetail(null);
    await load();
  });
  const openMoveMenu = (it: PendingItem) => guard(async () => {
    if (!lanesByBoard[it.path]) {
      const b = await kanban.getBoard(it.path);
      setLanesByBoard((m) => ({ ...m, [it.path]: b.lanes }));
    }
    setMoveFor((cur) => (cur === it.key ? null : it.key));
  });
  const moveTo = (it: PendingItem, lane: string) => guard(async () => {
    await kanban.patchCard(it.path, it.id, { lane });
    setMoveFor(null);
    await load();
  });
  const openDetails = (it: PendingItem) => {
    if (it.kind === "event") { setDetail(it); return; }
    void guard(async () => { setCardCtx({ board: await kanban.getBoard(it.path), hit: it }); });
  };
  const card = cardCtx?.board.lanes.flatMap((l) => l.cards.map((c) => ({ c, lane: l.id }))).find((x) => x.c.id === cardCtx.hit.id);

  return (
    <div className="co-stack">
      {failed && (
        <p className="co-error" role="alert">
          {t("collab.overview.loadFailed")}{" "}
          <Button variant="ghost" size="compact" onClick={() => void load()}>{t("collab.overview.retry")}</Button>
        </p>
      )}

      {!failed && <section aria-label={t("collab.overview.indicators")} className="co-kpi-groups">
        <div>
          <h3 className="co-kpi-title">{t("collab.overview.mine")}</h3>
          <ul className="co-kpis">
            <Kpi label={t("collab.overview.kpi.pending")} value={kpis.pending} />
            <Kpi label={t("collab.overview.kpi.overdue")} value={kpis.overdue} tone={kpis.overdue ? "warn" : undefined} />
          </ul>
        </div>
        <div>
          <h3 className="co-kpi-title">{t("collab.overview.allBoards")}</h3>
          <ul className="co-kpis">
            <Kpi label={t("collab.overview.kpi.overdue")} value={kpis.boardsOverdue} tone={kpis.boardsOverdue ? "warn" : undefined} />
            <Kpi label={t("collab.overview.kpi.completed")} value={`${kpis.completedCards}/${kpis.totalCards}`} />
          </ul>
        </div>
      </section>}

      {pending.length > 0 && <section aria-label={t("collab.overview.pending")}>
        <h3 className="co-h3">{t("collab.overview.pending")}</h3>
        <ul className="co-feed">
          {shownPending.shown.map((it) => (
            <li key={it.key} className="co-feed-row">
              <span className="co-dot" aria-hidden />
              <div className="co-grow">
                <p className="co-feed-title">{it.title}</p>
                <p className="co-sub">
                  {t(it.kind === "card" ? "collab.overview.card" : "collab.overview.event")}
                  {it.origin ? ` · ${it.origin}` : ""}
                  {it.due && <span className={isOverdue(it.due, today) ? "co-late" : ""}> · {t("collab.overview.due", { date: it.due })}</span>}
                </p>
              </div>
              <div className="co-icons">
                {it.kind === "event" && <span className="co-icon-spacer" aria-hidden />}
                {it.kind === "card" && (
                  <span className="co-menu">
                    <IconBtn label={t("collab.overview.move")} onClick={() => void openMoveMenu(it)}><ArrowRightLeft size={14} /></IconBtn>
                    {moveFor === it.key && (
                      <ul className="co-menu-list" role="menu">
                        {(lanesByBoard[it.path] ?? []).filter((l) => l.id !== it.laneId).map((l) => (
                          <li key={l.id}><button type="button" role="menuitem" onClick={() => void moveTo(it, l.id)}>{l.title}</button></li>
                        ))}
                      </ul>
                    )}
                  </span>
                )}
                <IconBtn label={t("collab.overview.complete")} onClick={() => void complete(it)}><Check size={14} /></IconBtn>
                <IconBtn label={t("collab.overview.details")} onClick={() => openDetails(it)}><Eye size={14} /></IconBtn>
                <IconBtn label={t(it.kind === "card" ? "collab.overview.goBoard" : "collab.overview.goCalendar")} onClick={() => onOpenInVault(it.path)}><ExternalLink size={14} /></IconBtn>
              </div>
            </li>
          ))}
        </ul>
        {shownPending.hidden > 0 && !allPending && (
          <Button variant="ghost" size="compact" onClick={() => setAllPending(true)}>{t("collab.overview.seeAll", { n: shownPending.hidden })}</Button>
        )}
      </section>}

      {rows.length > 0 && (
        <section aria-label={t("collab.overview.boards")}>
          <h3 className="co-h3">{t("collab.overview.boards")}</h3>
          <ul className="co-boards">
            {shownBoards.shown.map((b) => (
              <li key={b.path} className="co-board">
                <button type="button" className="co-board-head" onClick={() => onOpenInVault(b.path)} title={t("collab.overview.goBoard")}>
                  <strong>{b.title}</strong>
                  <span className="co-sub">
                    {t("collab.overview.boardSummary", { done: b.done, total: b.total, pct: b.pct })}
                    {b.overdue ? <span className="co-late"> · {t("collab.overview.boardOverdue", { n: b.overdue })}</span> : null}
                  </span>
                </button>
                <div className="co-bar" role="progressbar" aria-label={b.title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={b.pct}>
                  <span style={{ width: `${b.pct}%` }} />
                </div>
                <ul className="co-lanes">
                  {b.lanes.map((l, i) => <li key={l.id ?? i}><span>{l.title}</span><b>{l.count}</b></li>)}
                </ul>
              </li>
            ))}
          </ul>
          {shownBoards.hidden > 0 && !allBoards && (
            <Button variant="ghost" size="compact" onClick={() => setAllBoards(true)}>{t("collab.overview.seeAll", { n: shownBoards.hidden })}</Button>
          )}
        </section>
      )}

      {cardCtx && card && (
        <CardDialog
          boardPath={cardCtx.hit.path} lanes={cardCtx.board.lanes} card={card.c} laneId={card.lane}
          onClose={() => setCardCtx(null)}
          onChanged={async () => { setCardCtx({ board: await kanban.getBoard(cardCtx.hit.path), hit: cardCtx.hit }); await load(); }}
        />
      )}
      {detail && (
        <Dialog open title={detail.title} onClose={() => setDetail(null)} actions={
          <>
            <Button variant="ghost" onClick={() => setDetail(null)}>{t("collab.overview.close")}</Button>
            <Button variant="secondary" onClick={() => onOpenInVault(detail.path)}>{t("collab.overview.goCalendar")}</Button>
            <Button variant="primary" onClick={() => void complete(detail)}>{t("collab.overview.complete")}</Button>
          </>
        }>
          <p className="co-sub">{detail.origin}{detail.due ? ` · ${t("collab.overview.due", { date: detail.due })}` : ""}</p>
        </Dialog>
      )}
    </div>
  );
}

function Kpi({ label, value, tone }: { label: string; value: number | string; tone?: "warn" }) {
  return (
    <li className={`co-kpi${tone ? ` co-kpi-${tone}` : ""}`}>
      <span className="co-kpi-value">{value}</span>
      <span className="co-sub">{label}</span>
    </li>
  );
}

function IconBtn({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return <Button variant="ghost" size="compact" aria-label={label} title={label} onClick={onClick}>{children}</Button>;
}
