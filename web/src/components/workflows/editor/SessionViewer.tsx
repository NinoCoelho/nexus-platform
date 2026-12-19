// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Button } from "../../Button";
import { Dialog } from "../../ui";
import { RichMarkdown } from "../../markdown/RichMarkdown";
import { kanban, type SessionMsg } from "../../kanban/api";
import { errorMessage, useT } from "../../../i18n";
import "../../kanban/kanban.css";

const short = (v: unknown) => {
  const s = typeof v === "string" ? v : JSON.stringify(v ?? "");
  return s.length > 160 ? `${s.slice(0, 160)}…` : s;
};

/** Read-only view of the (hidden) session an agent step ran in. Refreshes while the step is running. */
export function SessionViewer({ sessionId, bot, live, onClose }: { sessionId: string; bot?: string; live?: boolean; onClose: () => void }) {
  const { t } = useT();
  const [msgs, setMsgs] = useState<SessionMsg[]>([]);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let stop = false;
    const load = async () => {
      try {
        const d = await kanban.session(sessionId);
        if (!stop) { setMsgs(d.messages ?? []); setErr(""); }
      } catch (e) {
        if (!stop) setErr(errorMessage(e));
      } finally {
        if (!stop) setLoading(false);
      }
    };
    void load();
    const timer = live ? window.setInterval(() => void load(), 2500) : 0;
    return () => { stop = true; if (timer) window.clearInterval(timer); };
  }, [sessionId, live]);

  const visible = msgs.filter((m) => m.role === "assistant" || m.role === "user");
  const toolResult = (id?: string) => msgs.find((m) => m.role === "tool" && m.tool_call_id === id)?.content ?? "";

  return (
    <Dialog open wide title={t("workflows.ed.session.title")} onClose={onClose} actions={<Button variant="ghost" onClick={onClose}>{t("workflows.ed.session.close")}</Button>}>
      {bot && <p className="kbx-sub">{t("workflows.ed.session.bot", { bot })}</p>}
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      <div className="kbx-activity">
        {loading && <p className="kbx-empty">{t("workflows.ed.session.loading")}</p>}
        {!loading && !err && visible.length === 0 && <p className="kbx-empty">{t("workflows.ed.session.empty")}</p>}
        {visible.map((m, i) => (
          <div key={i} className={`kbx-msg ${m.role}`}>
            <span className="kbx-msg-role">{m.role === "user" ? t("workflows.ed.session.goal") : t("workflows.ed.session.agent")}</span>
            {m.content?.trim() && <div className="kbx-md"><RichMarkdown text={m.content.replace(/^<!-- nx:hidden-seed -->\n/, "")} /></div>}
            {m.tool_calls?.map((tc, j) => (
              <details key={j} className="kbx-tool">
                <summary><code>{tc.name}</code> <span>{short(tc.arguments)}</span></summary>
                <pre>{short(toolResult(tc.id)) || t("workflows.ed.session.noResult")}</pre>
              </details>
            ))}
          </div>
        ))}
        {live && <p className="kbx-empty">{t("workflows.ed.session.running")}</p>}
      </div>
    </Dialog>
  );
}
