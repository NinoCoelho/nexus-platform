// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { Send, Square } from "lucide-react";
import Md from "../apps/dashboard/Md";
import { useT } from "../../i18n";
import { useDashboardChat } from "./useDashboardChat";
import type { DashboardDoc } from "./editorModel";

/** Painel de chat com o agente ao lado do editor (sessão própria por dashboard). */
export default function EditorChat({ doc, onChanged }: { doc: DashboardDoc | null; onChanged: () => void }) {
  const { t } = useT();
  const chat = useDashboardChat(doc, onChanged);
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [chat.messages]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.trim() || chat.thinking) return;
    void chat.send(draft);
    setDraft("");
  };

  return (
    <aside className="de-chat" aria-label={t("dashboards.chat.title")}>
      <h3 className="de-chat-title">{t("dashboards.chat.title")}</h3>
      <div className="de-chat-msgs" aria-live="polite">
        {chat.messages.length === 0 && <p className="de-note">{t("dashboards.chat.empty")}</p>}
        {chat.messages.map((m, i) => (
          <div key={i} className={`de-msg de-msg-${m.role}`}>
            {m.role === "assistant"
              ? (m.content ? <Md sessionId={chat.sessionId}>{m.content}</Md> : <span className="de-note">{t("dashboards.chat.thinking")}</span>)
              : m.content}
          </div>
        ))}
        {chat.error && <p className="de-err" role="alert">{chat.error}</p>}
        <div ref={endRef} />
      </div>
      <form className="de-chat-input" onSubmit={submit}>
        <textarea
          className="input" rows={2} value={draft} placeholder={t("dashboards.chat.placeholder")} aria-label={t("dashboards.chat.placeholder")}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) submit(e); }}
        />
        {chat.thinking
          ? <button type="button" className="de-icon-btn" onClick={chat.stop} aria-label={t("dashboards.chat.stop")} title={t("dashboards.chat.stop")}><Square size={14} /></button>
          : <button type="submit" className="de-icon-btn" disabled={!draft.trim() || !doc} aria-label={t("dashboards.chat.send")} title={t("dashboards.chat.send")}><Send size={14} /></button>}
      </form>
    </aside>
  );
}
