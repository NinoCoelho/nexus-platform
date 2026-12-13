import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowLeft, Copy, Eraser } from "lucide-react";
import { api, sseStream } from "../api";
import { Button } from "../components/Button";

type Msg = { role: "user" | "assistant"; content: string };

export type BotRef = { id: string; name: string; icon: string; color: string };

export default function BotChat({ bot, onBack }: { bot: BotRef; onBack: () => void }) {
  const [sid, setSid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const loadThread = useCallback(async () => {
    setSid(null);
    setMessages([]);
    try {
      const data = await api<{ session_id?: string }>("GET", `/api/bots/${bot.id}/thread`);
      if (data.session_id) {
        setSid(data.session_id);
        const detail = await api<{ messages?: { role: string; content: string }[] }>(
          "GET",
          `/api/sessions/${data.session_id}`,
        );
        const history = (detail.messages ?? [])
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as Msg["role"], content: m.content }));
        setMessages(history);
      } else {
        setMessages([]);
      }
    } catch (e) {
      setError(String(e));
    }
  }, [bot.id]);

  useEffect(() => { void loadThread(); }, [loadThread]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages, thinking]);

  function grow() {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(180, el.scrollHeight) + "px";
  }

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    if (composerRef.current) composerRef.current.style.height = "auto";
    setBusy(true);
    setError("");
    setMessages((prev) => [...prev, { role: "user", content: text }, { role: "assistant", content: "" }]);
    try {
      const payload: Record<string, unknown> = { message: text, surface: "web", project_id: bot.id };
      if (sid) payload.session_id = sid;
      let gotContent = false;
      for await (const frame of sseStream("POST", "/api/chat/stream", payload)) {
        const obj = JSON.parse(frame.data) as Record<string, unknown>;
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (kind === "session" && typeof obj.session_id === "string") setSid(obj.session_id);
        if (kind === "thinking") { setThinking(true); continue; }
        if (kind === "delta" && typeof obj.text === "string" && obj.text) {
          gotContent = true;
          setThinking(false);
          setMessages((prev) => {
            const last = prev[prev.length - 1];
            return [...prev.slice(0, -1), { role: "assistant", content: last.content + obj.text }];
          });
        }
        const text0 = JSON.stringify(obj);
        if (text0.includes("quota_exceeded")) {
          setError("Quota excedida — use um reset ou aguarde a próxima semana.");
        }
        if (kind === "done") {
          const reply = obj.reply as string | undefined;
          if (!gotContent && reply) {
            setMessages((prev) => [...prev.slice(0, -1), { role: "assistant", content: reply }]);
          }
          if (typeof obj.session_id === "string") setSid(obj.session_id);
          break;
        }
        if (kind === "turn_settled") break;
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setThinking(false);
      setBusy(false);
    }
  }

  async function clearContext() {
    if (!sid) return;
    setError("");
    try {
      const r = await api<{ session_id: string }>("POST", `/api/sessions/${sid}/clear-context`);
      setSid(r.session_id);
      setMessages([]);
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <div className="chat-wrap">
      <div className="chat-main">
        <div className="bot-header">
          {onBack && (
            <button className="icon-btn" onClick={onBack} title="voltar para bots">
              <ArrowLeft size={16} />
            </button>
          )}
          <span className={`bot-avatar ${busy ? "working" : ""}`} style={{ background: `${bot.color}22`, color: bot.color }}>
            {bot.name[0].toUpperCase()}
          </span>
          <strong>{bot.name}</strong>
          <span className="muted" style={{ fontSize: 12 }}>mono chat · contexto com backup</span>
          <span style={{ marginLeft: "auto" }}>
            <button
              className="icon-btn"
              title="limpar contexto (arquiva com resumo; conteúdo fica consultável via history_recall)"
              onClick={() => void clearContext()}
              disabled={!sid || busy}
            >
              <Eraser size={16} />
            </button>
          </span>
        </div>
        {error && <div className="banner">{error}</div>}
        <div className="messages" ref={scroller}>
          {messages.length === 0 && (
            <p className="muted">
              Conversa com <strong>{bot.name}</strong> — uma thread contínua. Limpar
              contexto arquiva o conteúdo com resumo (consultável pelo agente via
              history_recall).
            </p>
          )}
          {messages.map((m, i) => {
            const isLast = i === messages.length - 1;
            if (m.role === "user") {
              return <div key={i} className="msg user">{m.content}</div>;
            }
            if (m.content) {
              return (
                <div key={i} className="msg-assistant-wrap">
                  <div className="msg assistant md">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                  </div>
                  {isLast && !busy && (
                    <div className="msg-actions">
                      <button
                        className="icon-btn"
                        title="copiar resposta"
                        onClick={() => navigator.clipboard.writeText(m.content)}
                      >
                        <Copy size={14} />
                      </button>
                    </div>
                  )}
                </div>
              );
            }
            return isLast && (thinking || busy) ? (
              <div key={i} className="msg assistant">
                <span className="thinking" aria-label="pensando">
                  <span /><span /><span />
                </span>
              </div>
            ) : null;
          })}
        </div>
        <div className="composer">
          <div className="composer-box">
            <textarea
              ref={composerRef}
              placeholder={`Fale com ${bot.name}…`}
              value={input}
              rows={1}
              onChange={(e) => { setInput(e.target.value); grow(); }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            <Button variant="primary" size="compact" onClick={() => void send()} disabled={busy || !input.trim()}>
              Enviar
            </Button>
          </div>
          <p className="composer-hint">Enter envia · Shift+Enter quebra linha</p>
        </div>
      </div>
    </div>
  );
}
