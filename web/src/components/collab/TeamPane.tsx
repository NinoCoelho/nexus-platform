// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Team: who has what on the boards I can already see, what got done this week, and the cards nobody owns.

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { kanban, type CardHit } from "../kanban/api";
import CardOpener from "./CardOpener";
import { sortTeam, teamRows, type TeamCard, type TeamSort } from "./model";
import { Avatar, Empty, PaneIntro, type Guard } from "./parts";

const LIMIT = 500;
const COLUMNS: TeamSort[] = ["who", "open", "overdue", "done"];

export default function TeamPane({ guard }: { guard: Guard }) {
  const { t } = useT();
  const [data, setData] = useState<{ open: CardHit[]; done: CardHit[] } | null>(null);
  const [who, setWho] = useState<string | null>(null);
  const [sort, setSort] = useState<{ by: TeamSort; reverse: boolean }>({ by: "overdue", reverse: false });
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

  if (!data) return <p className="co-hint">{t("common.loading")}</p>;
  const today = new Date().toLocaleDateString("en-CA");
  const rows = teamRows(data.open, data.done, today);
  const nobody = rows.find((r) => !r.who);
  const people = sortTeam(rows.filter((r) => r.who), sort.by, sort.reverse);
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

        {nobody && nobody.open.length > 0 && (
          <div className="co-callout">
            <div className="co-callout-head">
              <p className="co-grow">
                <strong>{t("collab.team.noOwner", { n: nobody.open.length })}</strong>
                {nobody.overdue > 0 && <span className="co-late"> · {t("collab.team.noOwnerLate", { n: nobody.overdue })}</span>}
                <span className="co-sub">{t("collab.team.noOwnerHint")}</span>
              </p>
              <Button size="compact" variant="secondary" aria-expanded={who === ""} onClick={() => setWho(who === "" ? null : "")}>
                {who === "" ? t("collab.team.hide") : t("collab.team.review")}
              </Button>
            </div>
            {who === "" && list(t("collab.team.openTitle"), [...nobody.open].sort((a, b) => Number(b.late) - Number(a.late)))}
          </div>
        )}

        {people.length > 0 && (
          <table className="co-table">
            <thead>
              <tr>
                {COLUMNS.map((c) => (
                  <th key={c} className={c === "who" ? "" : "co-num"} aria-sort={sort.by !== c ? "none" : (c === "who") !== sort.reverse ? "ascending" : "descending"}>
                    <button type="button" className="co-link" onClick={() => setSort({ by: c, reverse: sort.by === c && !sort.reverse })}>
                      {t(`collab.team.col.${c}` as I18nKey)}{sort.by === c ? ((c === "who") !== sort.reverse ? " ↑" : " ↓") : ""}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {people.map((r) => (
                <Fragment key={r.who}>
                  <tr className="co-person" onClick={() => setWho(who === r.who ? null : r.who)}>
                    <td>
                      <button type="button" className="co-link co-who" aria-expanded={who === r.who}>
                        {who === r.who ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                        <Avatar label={r.who} />
                        <span className="co-grow">{r.who}</span>
                      </button>
                    </td>
                    <td className="co-num">{r.open.length}</td>
                    <td className={`co-num${r.overdue ? " co-late" : ""}`}>{r.overdue}</td>
                    <td className="co-num">{r.done.length}</td>
                  </tr>
                  {who === r.who && (
                    <tr><td colSpan={COLUMNS.length}>{list(t("collab.team.openTitle"), r.open)}{list(t("collab.team.doneTitle"), r.done)}</td></tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {card && (
        <CardOpener path={card.path} cardId={card.id} onClose={() => setCard(null)} onChanged={() => void load()}
          onMissing={() => { setCard(null); setGone(true); }} />
      )}
    </div>
  );
}
