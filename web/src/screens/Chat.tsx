import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, sseStream } from "../api";
import { Button } from "../components/Button";
import { Copy } from "lucide-react";

type Msg = { role: "user" | "assistant"; content: string };
type SessionInfo = { id: string; title?: string };

export default function Chat() {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [quotaHit, setQuotaHit] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const refreshSessions = useCallback(async () => {
    try {
      const list = await api<SessionInfo[]>("GET", "/api/sessions?limit=50");
      setSessions(Array.isArray(list) ? list : []);
    } catch {
      setSessions([]);
    }
  }, []);
  useEffect(() => { void refreshSessions(); }, [refreshSessions]);

  useEffect(() => {
    if (!current) { setMessages([]); return; }
    api<{ messages?: { role: string; content: string }[] }>("GET", `/api/sessions/${current}`)
      .then((detail) => {
        const history = (detail.messages ?? [])
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as Msg["role"], content: m.content }));
        setMessages(history);
      })
      .catch(() => setMessages([]));
  }, [current]);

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
    setQuotaHit(null);
    setMessages((prev) => [...prev, { role: "user", content: text }, { role: "assistant", content: "" }]);
    try {
      const payload: Record<string, unknown> = { message: text, surface: "web" };
      if (current) payload.session_id = current;
      let gotContent = false;
      for await (const frame of sseStream("POST", "/api/chat/stream", payload)) {
        const obj = JSON.parse(frame.data) as Record<string, unknown>;
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (kind === "session" && typeof obj.session_id === "string") setCurrent(obj.session_id);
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
          setQuotaHit("Quota excedida — aguarde a próxima semana ou use um reset.");
        }
        if (kind === "done") {
          const reply = obj.reply as string | undefined;
          if (!gotContent && reply) {
            setMessages((prev) => [...prev.slice(0, -1), { role: "assistant", content: reply }]);
          }
          if (typeof obj.session_id === "string") setCurrent(obj.session_id);
          break;
        }
        if (kind === "turn_settled") break;
      }
    } catch (e) {
      setQuotaHit(String(e));
    } finally {
      setThinking(false);
      setBusy(false);
      void refreshSessions();
    }
  }

  return (
    <div className="chat-wrap">
      <aside className="chat-sessions">
        <Button variant="secondary" style={{ width: "100%" }} onClick={() => { setCurrent(null); setMessages([]); }}>
          + Nova conversa
        </Button>
        {sessions.map((s) => (
          <button key={s.id} className={`session ${s.id === current ? "active" : ""}`} onClick={() => setCurrent(s.id)} title={s.title || s.id}>
            {s.title || s.id.slice(0, 12)}
          </button>
        ))}
        {sessions.length === 0 && <p className="muted" style={{ padding: "var(--space-2)" }}>nenhuma sessão</p>}
      </aside>
      <div className="chat-main">
        {quotaHit && <div className="banner">{quotaHit}</div>}
        <div className="messages" ref={scroller}>
          {messages.length === 0 && <p className="muted">Converse com seu agente.</p>}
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
                        onClick={() => {
                          navigator.clipboard.writeText(m.content);
                          import("../components/ui").then(({ toast }) => toast("Copiado", "success"));
                        }}
                      >
                        <Copy size={14} />
                      </button>
                    </div>
                  )}
                </div>
              );
            }
            // assistant sem conteúdo: thinking na última, senão nada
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
          <p className="composer-hint">Enter envia · Shift+Enter quebra linha</p>
          <div className="composer-box">
            <textarea
              ref={composerRef}
              placeholder="Pergunte qualquer coisa…"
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
        </div>
      </div>
    </div>
  );
}
