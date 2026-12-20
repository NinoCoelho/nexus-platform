// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { forwardRef, useState } from "react";
import { RotateCcw, FileText, Image as ImageIcon, ArrowDown } from "lucide-react";
import { AssistantMsg, ThinkingRow } from "./AssistantMessage";
import { ToolTimeline } from "./ToolTimeline";
import { AgentStatus, agentStatusInfo } from "./AgentStatus";
import { IconByName, type BotItem } from "./bots";
import { TeamPassRow, isTeamPass } from "../bots/TeamPassRow";
import { UserText } from "./UserText";
import { RoutingCaption } from "./RoutingCaption";
import type { RetryOptions } from "../../apiRouting";
import { EMPTY_RESPONSE_STAMP, partialStamp, type Msg, type ThreadMark } from "./chatUtils";

/** Reading of the request: the live hint, or tier/domain from the turn's final summary. */
const msgHint = (m: Msg) =>
  m.hint ?? (m.routing?.tier || m.routing?.domain ? { tier: m.routing.tier, domain: m.routing.domain } : undefined);
import { useT } from "../../i18n";

/** Divider in the thread: compaction or fresh context — marks what changed without
 * looking like anyone's speech. */
function ThreadDivider({ mark }: { mark: ThreadMark }) {
  const { t } = useT();
  return (
    <div className={`thread-divider ${mark.kind}`} role="note">
      <span className="thread-divider-text">
        {mark.text}
        {mark.archivedSid && (
          <>
            {" · "}
            <span className="muted">{t("chat.thread.archived")}</span>
          </>
        )}
      </span>
    </div>
  );
}

type Props = {
  bot: BotItem | null;
  sid: string | null;
  messages: Msg[];
  marks: ThreadMark[];
  busy: boolean;
  thinking: boolean;
  onRewind: (seq: number | undefined, content: string) => void;
  onResend: () => void;
  onUndo: () => void;
  /** Redoes the last turn (retry-with); absent = no "try again" menu. */
  onRetryWith?: (o: RetryOptions) => void;
  onForward: (content: string) => void;
  /** Files dropped on the conversation area. */
  onDropFiles: (files: File[]) => void;
  /** Shows the "jump to bottom" shortcut (the user scrolled up). */
  showJump?: boolean;
  onJump?: () => void;
  /** Container scroll (to detect reading of earlier messages). */
  onScroll?: () => void;
};

/** Fio da conversa: bolhas, carimbos de turno parcial, marcos e status do agente. */
export const Thread = forwardRef<HTMLDivElement, Props>(function Thread(p, ref) {
  const { t } = useT();
  const { bot, sid, messages, marks, busy, thinking } = p;
  const [dragOver, setDragOver] = useState(false);

  const items = messages.map((m, i) => {
    const isLast = i === messages.length - 1;
    const dividers = marks
      .filter((mk) => mk.at === i)
      .map((mk, k) => <ThreadDivider key={`mk-${i}-${k}`} mark={mk} />);

    if (m.role === "user" && isTeamPass(m)) {
      return <div key={i}>{dividers}<TeamPassRow handle={m.team_pass ?? ""} /></div>;
    }

    if (m.role === "user") {
      const canRewind = !busy && sid != null && m.seq !== undefined;
      return (
        <div key={i} className="msg-user-wrap">
          {dividers}
          <div className="msg user">
            {m.attachments && m.attachments.length > 0 && (
              <span className="msg-attachments">
                {m.attachments.map((a) => (
                  <span key={a.vaultPath} className="att-chip sent" title={a.vaultPath}>
                    {(a.mime ?? "").startsWith("image/") || /\.(png|jpe?g|gif|webp)$/i.test(a.name)
                      ? <ImageIcon size={13} />
                      : <FileText size={13} />}
                    <span className="att-name">{a.name}</span>
                  </span>
                ))}
              </span>
            )}
            <UserText text={m.content} />
          </div>
          {canRewind && (
            <button
              className="msg-rewind"
              title={t("chat.thread.rewindTitle")}
              aria-label={t("chat.thread.rewindAria")}
              onClick={() => p.onRewind(m.seq, m.content)}
            >
              <RotateCcw size={13} /> {t("chat.thread.rewind")}
            </button>
          )}
        </div>
      );
    }

    const common = {
      sid: sid ?? undefined,
      seq: m.seq,
      pinned: m.pinned,
      feedback: m.feedback,
      bot: m.bot,
      tools: m.tools,
      planResult: m.planResult,
      reasoning: m.reasoning,
      reasoningLive: isLast && busy,
      hint: msgHint(m),
      onUndo: isLast && !busy ? p.onUndo : undefined,
    };

    // Partial-turn stamp: a notice, not assistant speech.
    const stamp = partialStamp(m.content);
    if (stamp) {
      return (
        <div key={i} className="msg assistant">
          {dividers}
          <div className="partial-note">
            {stamp.label}
            {!busy && m.content.startsWith(EMPTY_RESPONSE_STAMP) && (
              <>{" "}<button className="linkish" onClick={p.onResend}>{t("chat.thread.resend")}</button></>
            )}
          </div>
          {stamp.rest && (
            <AssistantMsg {...common} content={stamp.rest} onForward={() => p.onForward(stamp.rest)} />
          )}
        </div>
      );
    }
    if (m.content) {
      return (
        <div key={i} className="msg-group">
          {dividers}
          <AssistantMsg {...common} content={m.content} onForward={() => p.onForward(m.content)} />
          {m.routing && (
            <RoutingCaption
              routing={m.routing}
              canRetry={isLast && !busy && sid != null && !!p.onRetryWith}
              onRetry={(o) => p.onRetryWith?.(o)}
            />
          )}
        </div>
      );
    }
    // No text yet: only reasoning/tools, or the three dots.
    if (m.tools?.length || m.reasoning || m.hint) {
      return (
        <div key={i} className="msg-group">
          {dividers}
          <div className="msg-assistant-wrap">
            {m.bot && <span className="bot-chip">@{m.bot.handle} · {m.bot.name}</span>}
            <ThinkingRow text={m.reasoning} live={isLast && busy} hint={msgHint(m)} />
            {m.tools?.length ? <ToolTimeline steps={m.tools} /> : null}
          </div>
        </div>
      );
    }
    return isLast && (thinking || busy) ? (
      <div key={i} className="msg assistant">
        {dividers}
        <span className="thinking" aria-label={t("chat.thread.thinking")}><span /><span /><span /></span>
      </div>
    ) : dividers.length ? <div key={i}>{dividers}</div> : null;
  });

  return (
    <div
      className={`messages ${dragOver ? "drag-over" : ""}`}
      ref={ref}
      onScroll={p.onScroll}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragOver(true);
        }
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragOver(false);
      }}
      onDrop={(e) => {
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        setDragOver(false);
        p.onDropFiles(Array.from(e.dataTransfer.files));
      }}
    >
      {dragOver && <div className="drop-hint">{t("chat.thread.drop")}</div>}
      {messages.length === 0 && marks.length === 0 && bot && (
        <div className="chat-empty">
          <span className="chat-empty-mark" style={{ color: bot.color || "var(--accent)" }}>
            <IconByName name={bot.icon || "Sparkles"} size={22} color={bot.color || "#6d4acb"} />
          </span>
          <h2>{bot.name}</h2>
          <p>
            {t("chat.thread.empty")}
          </p>
        </div>
      )}
      {items}
      {marks.filter((mk) => mk.at >= messages.length).map((mk, k) => (
        <ThreadDivider key={`tail-${k}`} mark={mk} />
      ))}
      <AgentStatus info={agentStatusInfo(messages, busy, thinking)} />
      {p.showJump && (
        <button type="button" className="scroll-jump" onClick={p.onJump} aria-label={t("chat.thread.jumpAria")} title={t("chat.thread.jump")}>
          <ArrowDown size={16} />
          {busy && <span className="scroll-jump-live" aria-hidden />}
        </button>
      )}
    </div>
  );
});
