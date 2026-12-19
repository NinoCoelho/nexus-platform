// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { errorMessage, useT } from "../../i18n";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { kanban, type Card, type SessionMsg } from "./api";
import { statusLabel } from "./CardDialog";

const short = (v: unknown) => {
  const s = typeof v === "string" ? v : JSON.stringify(v ?? "");
  return s.length > 160 ? `${s.slice(0, 160)}…` : s;
};

/** Janela somente-leitura para a execução do agente ligada ao card. Enquanto o card está "executando", atualiza sozinha. */
export function ActivityDialog({ boardPath, card, onClose }: { boardPath: string; card: Card; onClose: () => void }) {
  const { t } = useT();
  const [msgs, setMsgs] = useState<SessionMsg[]>([]);
  const [sessions, setSessions] = useState<{ id: string; title: string; updated_at: string }[]>([]);
  const [sid, setSid] = useState(card.session_id ?? "");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const endRef = useRef<HTMLDivElement>(null);
  const live = card.status === "running";

  useEffect(() => {
    void kanban.sessions(boardPath, card.id).then((s) => {
      setSessions(s);
      setSid((cur) => cur || s[0]?.id || "");
    });
  }, [boardPath, card.id]);

  useEffect(() => {
    if (!sid) { setLoading(false); return; }
    let stop = false;
    const load = async () => {
      try {
        const d = await kanban.session(sid);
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
  }, [sid, live]);

  useEffect(() => { if (live) endRef.current?.scrollIntoView({ block: "end" }); }, [msgs, live]);

  const visible = msgs.filter((m) => m.role === "assistant" || m.role === "user");
  const toolResult = (id?: string) => msgs.find((m) => m.role === "tool" && m.tool_call_id === id)?.content ?? "";

  return (
    <Dialog open wide title={t("kanban.activity.title", { title: card.title })} onClose={onClose} actions={<Button variant="ghost" onClick={onClose}>{t("kanban.action.close")}</Button>}>
      <p className="kbx-sub">
        {card.status ? <span className={`kbx-status ${card.status}`}>{statusLabel(card.status)}</span> : t("kanban.activity.noRun")}
        {sessions.length > 1 && (
          <select className="input kbx-sess" aria-label={t("kanban.activity.session")} value={sid} onChange={(e) => { setLoading(true); setSid(e.target.value); }}>
            {sessions.map((s) => <option key={s.id} value={s.id}>{s.title || s.id.slice(0, 8)} · {s.updated_at}</option>)}
          </select>
        )}
      </p>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      <div className="kbx-activity">
        {loading && <p className="kbx-empty">{t("kanban.activity.loading")}</p>}
        {!loading && !sid && <p className="kbx-empty">{t("kanban.activity.never")}</p>}
        {visible.map((m, i) => (
          <div key={i} className={`kbx-msg ${m.role}`}>
            <span className="kbx-msg-role">{m.role === "user" ? t("kanban.activity.request") : t("kanban.activity.agent")}</span>
            {m.content?.trim() && <div className="kbx-md"><RichMarkdown text={m.content.replace(/^<!-- nx:hidden-seed -->\n/, "")} /></div>}
            {m.tool_calls?.map((tc, j) => (
              <details key={j} className="kbx-tool">
                <summary><code>{tc.name}</code> <span>{short(tc.arguments)}</span></summary>
                <pre>{short(toolResult(tc.id)) || t("kanban.activity.noResult")}</pre>
              </details>
            ))}
          </div>
        ))}
        {live && <p className="kbx-empty">{t("kanban.activity.running")}</p>}
        <div ref={endRef} />
      </div>
    </Dialog>
  );
}
