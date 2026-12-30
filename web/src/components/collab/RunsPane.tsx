// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// What my bots ran on their own. A run carries no success/failure, so none is shown; repeats are grouped.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { useT } from "../../i18n";
import { Button } from "../Button";
import { useNotifications } from "../notifications/NotificationsProvider";
import { groupRuns, type BotRun } from "./model";
import { Empty, PaneIntro, When } from "./parts";

const PER_BOT = 30;

export default function RunsPane() {
  const { t } = useT();
  const { peekSession } = useNotifications();
  const [runs, setRuns] = useState<BotRun[] | null>(null);

  useEffect(() => {
    void (async () => {
      const bots = await api<{ id: string; handle?: string; name?: string; kind?: string }[]>("GET", "/api/bots")
        .catch(() => []);
      const all = await Promise.all(bots.filter((b) => b.kind !== "main").slice(0, 20).map((b) =>
        api<{ id: string; title: string; updated_at: number }[]>("GET", `/api/bots/${encodeURIComponent(b.id)}/activity?limit=${PER_BOT}`)
          .then((rows) => rows.map((r) => ({ ...r, bot: b.handle || b.name || b.id })))
          .catch(() => [] as BotRun[])));
      setRuns(all.flat());
    })();
  }, []);

  if (!runs) return <p className="co-hint">{t("common.loading")}</p>;
  const when = (r: BotRun) => <When iso={new Date(r.updated_at * 1000).toISOString()} />;
  const view = (r: BotRun) => <Button size="compact" variant="secondary" onClick={() => peekSession(r.id)}>{t("collab.inbox.view")}</Button>;

  return (
    <section aria-label={t("collab.team.runs")}>
      <PaneIntro title={t("collab.team.runs")} text={t("collab.team.runsHint")} />
      {!runs.length && <Empty title={t("collab.runs.emptyTitle")} text={t("collab.runs.emptyText")} />}
      <ul className="co-feed">
        {groupRuns(runs).map((g) => (
          <li key={g.key} className="co-feed-row">
            <div className="co-grow">
              <p className="co-feed-title">{g.title}</p>
              <p className="co-sub">@{g.bot} · {when(g.runs[0])}</p>
              {g.runs.length > 1 && (
                <details className="co-runs">
                  <summary>{t("collab.runs.count", { n: g.runs.length })}</summary>
                  <ul>
                    {g.runs.map((r) => <li key={r.id}>{when(r)} {view(r)}</li>)}
                  </ul>
                </details>
              )}
            </div>
            {view(g.runs[0])}
          </li>
        ))}
      </ul>
    </section>
  );
}
