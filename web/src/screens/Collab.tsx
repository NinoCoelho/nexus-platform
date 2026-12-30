// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Collaboration: overview (decisions, my pending work, board indicators, activity), shared folders and who can use them,
// and skills shared at the source. The panes live in components/collab/.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { errorMessage, useT } from "../i18n";
import { Tabs } from "../components/Tabs";
import { Badge } from "../components/ui";
import { isNotice, type InboxItem } from "../components/collab/model";
import FoldersPane from "../components/collab/FoldersPane";
import InboxPane, { type TabId } from "../components/collab/InboxPane";
import TeamPane from "../components/collab/TeamPane";
import SkillsPane from "../components/collab/SkillsPane";
import RunsPane from "../components/collab/RunsPane";
import "../styles/collab.css";

export default function Collab({ onOpenInVault, onUnread, me = "", tick = 0 }: {
  onOpenInVault: (path: string) => void;
  onUnread?: (n: number) => void;
  /** E-mail of the signed-in user (to say "you" / "owned by me"). */
  me?: string;
  /** Id of the newest inbox item seen by the shell; a change reloads the screen. */
  tick?: number;
}) {
  const { t } = useT();
  const [tab, setTab] = useState<TabId>("inbox");
  const [inbox, setInbox] = useState<InboxItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [error, setError] = useState("");
  const [folderId, setFolderId] = useState<string | null>(null);

  const guard = useCallback(async (fn: () => Promise<void>) => {
    setError("");
    try { await fn(); } catch (e) { setError(errorMessage(e) || t("collab.error.generic")); }
  }, [t]);

  const loadInbox = useCallback(() => guard(async () => {
    const r = await api<{ items: InboxItem[]; unread: number }>("GET", "/api/inbox?limit=100");
    setInbox(r.items);
    // Bot notices are counted on the bell and on each bot, not in this tab.
    setUnread(Math.max(0, r.unread - r.items.filter((i) => isNotice(i) && !i.read_at).length));
    onUnread?.(r.unread); // the shell subtracts them itself
  }), [guard, onUnread]);
  useEffect(() => { void loadInbox(); }, [loadInbox, tick]);

  return (
    <div className="co">
      <header className="co-top">
        <h2 className="co-title">{t("collab.title")}</h2>
        <p className="co-lead">{t("collab.lead")}</p>
      </header>
      {error && <p className="co-error" role="alert">{error}</p>}
      <Tabs
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        label={t("collab.title")}
        tabs={[
          { id: "inbox", label: t("collab.tab.inbox"), badge: unread > 0 ? <Badge tone="accent">{unread}</Badge> : undefined },
          { id: "team", label: t("collab.tab.team") },
          { id: "runs", label: t("collab.tab.runs") },
          { id: "folders", label: t("collab.tab.folders") },
          { id: "skills", label: t("collab.tab.skills") },
        ]}
      >
        {tab === "inbox" && (
          <InboxPane items={inbox} unread={unread} guard={guard} reload={loadInbox} goTab={setTab}
            openFolder={(id) => { setFolderId(id); setTab("folders"); }} onOpenInVault={onOpenInVault} me={me} />
        )}
        {tab === "folders" && <FoldersPane initialId={folderId} guard={guard} onOpenInVault={onOpenInVault} me={me} />}
        {tab === "team" && <TeamPane guard={guard} />}
        {tab === "skills" && <SkillsPane guard={guard} />}
        {tab === "runs" && <RunsPane />}
      </Tabs>
    </div>
  );
}
