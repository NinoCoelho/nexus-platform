// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { fmtWhen } from "../mind/http";
import { brainApi, type BrainOverview } from "./api";
import NoteList from "./NoteList";
import { useT } from "../../i18n";

export default function BrainToday({ onOpenInVault, onGoKnowledge }: { onOpenInVault?: (p: string) => void; onGoKnowledge: () => void }) {
  const { t } = useT();
  const [ov, setOv] = useState<BrainOverview | null>(null);
  const loadOv = useCallback(() => { brainApi.overview().then(setOv).catch(() => undefined); }, []);
  useEffect(loadOv, [loadOv]);

  const stat = (n: number | string, label: string, onClick?: () => void) => (
    <div className={`bn-stat ${onClick ? "link" : ""}`} {...(onClick ? { role: "button", tabIndex: 0, onClick, onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") onClick(); } } : {})}>
      <b>{n}</b><span>{label}</span>
    </div>
  );
  return (
    <div className="bn-page">
      <header className="bn-hero">
        <h2>{t("brain.hero.title")}</h2>
        <p>{ov?.last_updated ? t("brain.hero.last", { when: fmtWhen(ov.last_updated) }) : t("brain.hero.empty")}</p>
        {ov && (
          <div className="bn-stats">
            {stat(ov.new_this_week, t("brain.stat.week"))}
            {stat(ov.memories, t("brain.stat.memories"))}
            {stat(ov.insights, t("brain.stat.insights"))}
            {ov.graph.enabled && stat(ov.graph.entities, t("brain.stat.entities"), onGoKnowledge)}
          </div>
        )}
        {ov?.graph.enabled && ov.graph.top.length > 0 && (
          <p className="bn-top-ents">{t("brain.hero.top")} {ov.graph.top.map((e) => e.name).join(" · ")}</p>
        )}
      </header>
      <h3 className="bn-h">{t("brain.feed.title")}</h3>
      <NoteList onOpenInVault={onOpenInVault} onChanged={loadOv} />
    </div>
  );
}
