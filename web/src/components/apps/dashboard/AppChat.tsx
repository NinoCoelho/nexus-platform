// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Bolha de chat flutuante do banco: recolhida vira um botão no canto; aberta,
 * um painel redimensionável com a conversa ligada ao `chat_session_id` do
 * `_data.md`. É o consultor do banco — ações por linha vão para o chat
 * principal, não para cá.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MessageSquare, Send, Square, X } from "lucide-react";
import { useDatabaseChatSession, type BubbleMessage } from "./useDatabaseChatSession";
import Md from "./Md";
import { useT } from "../../../i18n";

const SIZE_KEY = "nexus.dataBubbleSize";
const MIN_W = 320;
const MIN_H = 360;
const DEFAULT_W = 380;
const DEFAULT_H = 560;

function loadStoredSize(): { w: number; h: number } {
  try {
    const raw = localStorage.getItem(SIZE_KEY);
    if (!raw) return { w: DEFAULT_W, h: DEFAULT_H };
    const p = JSON.parse(raw) as { w?: number; h?: number };
    return { w: Math.max(MIN_W, Number(p.w) || DEFAULT_W), h: Math.max(MIN_H, Number(p.h) || DEFAULT_H) };
  } catch {
    return { w: DEFAULT_W, h: DEFAULT_H };
  }
}

interface Props {
  folder: string;
  databaseTitle?: string;
  /** Dispara ao fim de cada turno — o dashboard recarrega o `_data.md` para
   *  mostrar ações/widgets criados pelo agente. */
  onTurnComplete?: () => void;
}

export default function AppChat({ folder, databaseTitle, onTurnComplete }: Props) {
  const { t } = useT();
  const session = useDatabaseChatSession(folder, { onTurnComplete });
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(loadStoredSize);

  useEffect(() => {
    try { localStorage.setItem(SIZE_KEY, JSON.stringify(size)); } catch { /* sem storage */ }
  }, [size]);

  const handleResizeStart = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    const sx = e.clientX, sy = e.clientY, sw = size.w, sh = size.h;
    const onMove = (ev: MouseEvent) => {
      setSize({
        w: Math.max(MIN_W, Math.min(window.innerWidth - 32, sw + (sx - ev.clientX))),
        h: Math.max(MIN_H, Math.min(window.innerHeight - 32, sh + (sy - ev.clientY))),
      });
    };
    const onUp = () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
    document.body.style.cursor = "nwse-resize";
    document.body.style.userSelect = "none";
  }, [size]);

  const visible = useMemo<BubbleMessage[]>(
    () => session.messages.filter((m) => !m.hidden && (m.content.trim().length > 0 || m.pending)),
    [session.messages],
  );

  useEffect(() => {
    if (!open) return;
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [open, visible.length, visible[visible.length - 1]?.content, session.thinking]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.trim() || session.thinking) return;
    const text = draft;
    setDraft("");
    void session.send(text);
  };

  if (!open) {
    return (
      <button type="button" className="ad-fab" onClick={() => setOpen(true)} title={t("apps.chat.fabTitle")} aria-label={t("apps.chat.fabAria")}>
        <MessageSquare size={16} /> Chat
      </button>
    );
  }

  return (
    <div className="ad-bubble" style={{ width: size.w, height: size.h }}>
      <div className="ad-bubble-resize" onMouseDown={handleResizeStart} role="separator" aria-label={t("apps.chat.resizeAria")} title={t("apps.chat.resizeTitle")} />
      <header className="ad-bubble-head">
        <span className="ad-bubble-title">
          <MessageSquare size={15} />
          {databaseTitle || folder.split("/").pop() || "Banco"}
        </span>
        <button type="button" className="ad-icon-btn" onClick={() => setOpen(false)} title={t("apps.chat.collapse")} aria-label={t("apps.chat.collapseAria")}>
          <X size={15} />
        </button>
      </header>

      <div ref={scrollRef} className="ad-bubble-msgs">
        {visible.length === 0 && !session.bootstrapping && !session.thinking && (
          <p className="ad-bubble-empty">{t("apps.chat.empty")}</p>
        )}
        {session.bootstrapping && <p className="ad-bubble-empty">{t("apps.chat.preparing")}</p>}
        {visible.map((m, i) => (
          <div key={i} className={`ad-msg ad-msg-${m.role}`}>
            {m.role === "assistant"
              ? m.content
                ? <Md sessionId={session.sessionId}>{m.content}</Md>
                : <span className="ad-spin" aria-label={t("apps.chat.thinking")} />
              : m.content}
          </div>
        ))}
        {session.error && <div className="ad-error">{session.error}</div>}
      </div>

      <form className="ad-bubble-input" onSubmit={submit}>
        <input
          className="input"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={t("apps.chat.placeholder")}
          disabled={session.thinking}
        />
        {session.thinking ? (
          <button type="button" className="ad-icon-btn ad-send" onClick={session.stop} aria-label={t("apps.chat.stop")} title={t("apps.chat.stop")}>
            <Square size={14} />
          </button>
        ) : (
          <button type="submit" className="ad-icon-btn ad-send" disabled={!draft.trim()} aria-label={t("apps.chat.send")} title={t("apps.chat.send")}>
            <Send size={15} />
          </button>
        )}
      </form>
    </div>
  );
}
