import { forwardRef, useState } from "react";
import { RotateCcw, FileText, Image as ImageIcon, ArrowDown } from "lucide-react";
import { AssistantMsg, Reasoning } from "./AssistantMessage";
import { ToolTimeline } from "./ToolTimeline";
import { AgentStatus, agentStatusInfo } from "./AgentStatus";
import type { RoutingHint } from "./liveWords";
import { IconByName, type BotItem } from "./bots";
import { TeamPassRow, isTeamPass } from "../bots/TeamPassRow";
import { RoutingCaption } from "./RoutingCaption";
import type { RetryOptions } from "../../apiRouting";
import { EMPTY_RESPONSE_STAMP, partialStamp, type Msg, type ThreadMark } from "./chatUtils";

/** Divisor no fio: compactação ou contexto novo — marca o que mudou sem
 * parecer fala de ninguém. */
function ThreadDivider({ mark }: { mark: ThreadMark }) {
  return (
    <div className={`thread-divider ${mark.kind}`} role="note">
      <span className="thread-divider-text">
        {mark.text}
        {mark.archivedSid && (
          <>
            {" · "}
            <span className="muted">arquivada em Sessões</span>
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
  /** Como o pedido foi lido (evento `routing_hint`), em linguagem amigável. */
  hint?: RoutingHint | null;
  onRewind: (seq: number | undefined, content: string) => void;
  onResend: () => void;
  onUndo: () => void;
  /** Refaz o último turno (retry-with); ausente = sem menu "tentar de novo". */
  onRetryWith?: (o: RetryOptions) => void;
  onForward: (content: string) => void;
  /** Arquivos soltos na área da conversa. */
  onDropFiles: (files: File[]) => void;
  /** Mostra o atalho "ir ao final" (o usuário rolou para cima). */
  showJump?: boolean;
  onJump?: () => void;
  /** Rolagem do contêiner (para detectar leitura de mensagens anteriores). */
  onScroll?: () => void;
};

/** Fio da conversa: bolhas, carimbos de turno parcial, marcos e status do agente. */
export const Thread = forwardRef<HTMLDivElement, Props>(function Thread(p, ref) {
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
            {m.content}
          </div>
          {canRewind && (
            <button
              className="msg-rewind"
              title="Retroceder o contexto para este ponto — o que veio depois é removido e a mensagem volta ao composer"
              aria-label="Retroceder contexto para antes desta mensagem"
              onClick={() => p.onRewind(m.seq, m.content)}
            >
              <RotateCcw size={13} /> Retroceder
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
      reasoning: m.reasoning,
      reasoningLive: isLast && busy,
      onUndo: isLast && !busy ? p.onUndo : undefined,
    };

    // Carimbo de turno parcial: aviso, não fala do assistente.
    const stamp = partialStamp(m.content);
    if (stamp) {
      return (
        <div key={i} className="msg assistant">
          {dividers}
          <div className="partial-note">
            {stamp.label}
            {!busy && m.content.startsWith(EMPTY_RESPONSE_STAMP) && (
              <>{" "}<button className="linkish" onClick={p.onResend}>Reenvie a mensagem</button></>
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
    // Sem texto ainda: só raciocínio/ferramentas, ou os três pontinhos.
    if (m.tools?.length || m.reasoning) {
      return (
        <div key={i} className="msg-group">
          {dividers}
          <div className="msg-assistant-wrap">
            {m.bot && <span className="bot-chip">@{m.bot.handle} · {m.bot.name}</span>}
            {m.reasoning && <Reasoning text={m.reasoning} live={isLast && busy} />}
            {m.tools?.length ? <ToolTimeline steps={m.tools} /> : null}
          </div>
        </div>
      );
    }
    return isLast && (thinking || busy) ? (
      <div key={i} className="msg assistant">
        {dividers}
        <span className="thinking" aria-label="pensando"><span /><span /><span /></span>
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
      {dragOver && <div className="drop-hint">Solte para anexar</div>}
      {messages.length === 0 && marks.length === 0 && bot && (
        <div className="chat-empty">
          <span className="chat-empty-mark" style={{ color: bot.color || "var(--accent)" }}>
            <IconByName name={bot.icon || "Sparkles"} size={22} color={bot.color || "#6d4acb"} />
          </span>
          <h2>{bot.name}</h2>
          <p>
            O que vamos fazer hoje? Pode escrever, colar uma imagem ou arrastar
            um arquivo. O que importar fica guardado no seu vault.
          </p>
        </div>
      )}
      {items}
      {marks.filter((mk) => mk.at >= messages.length).map((mk, k) => (
        <ThreadDivider key={`tail-${k}`} mark={mk} />
      ))}
      <AgentStatus info={agentStatusInfo(messages, busy, thinking)} hint={p.hint} />
      {p.showJump && (
        <button type="button" className="scroll-jump" onClick={p.onJump} aria-label="Ir para o final da conversa" title="Ir para o final">
          <ArrowDown size={16} />
          {busy && <span className="scroll-jump-live" aria-hidden />}
        </button>
      )}
    </div>
  );
});
