import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bot, Brain, Code, Book, Sparkles, Search, Mail, CalendarDays,
  PenLine, Briefcase, GraduationCap, Heart, MessageSquare, Eraser, Copy,
  MoreHorizontal,
  Pencil,
} from "lucide-react";
import { api, sseStream } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { Dialog, ConfirmDialog } from "../components/ui";

type Msg = { role: "user" | "assistant"; content: string };
type BotItem = {
  id: string;
  name: string;
  handle: string;
  icon: string;
  color: string;
  persona: string;
  description: string;
  session_id: string;
  lastMessage?: string;
  working?: boolean;
};

const ICON_SET = [
  "Sparkles", "Bot", "Brain", "Code", "Book", "Search", "Mail", "CalendarDays",
  "PenLine", "Briefcase", "GraduationCap", "Heart", "MessageSquare",
] as const;
const COLOR_SET = ["#6d4acb", "#1d4ed8", "#0f766e", "#b45309", "#b91c1c", "#be185d"];

function IconByName({ name, size = 18, color }: { name: string; size?: number; color?: string }) {
  const set = { Sparkles, Bot, Brain, Code, Book, Search, Mail, CalendarDays, PenLine, Briefcase, GraduationCap, Heart, MessageSquare } as const;
  const Cmp = (set as Record<string, typeof Sparkles>)[name] ?? Sparkles;
  return <Cmp size={size} color={color} />;
}

const MASTER_BOT = {
  name: "Master",
  persona:
    "Você é o assistente pessoal do usuário no Nexus Platform. Estilo: direto e prático, em português. Use o vault para notas e projetos, prefira respostas curtas com próximos passos claros.",
  icon: "Sparkles",
  color: "#6d4acb",
};

export default function Chat() {
  const [bots, setBots] = useState<BotItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sid, setSid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [quotaHit, setQuotaHit] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<BotItem | null>(null);
  const [deleting, setDeleting] = useState<BotItem | null>(null);
  const [form, setForm] = useState({ name: "", persona: "", icon: "Bot", color: COLOR_SET[1] });
  const [menuBot, setMenuBot] = useState<{ bot: BotItem; top: number; left: number } | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const bootstrapped = useRef(false);

  const selected = bots.find((b) => b.id === selectedId) ?? null;

  // ---- bootstrap: garante o bot Master no primeiro acesso -----------------
  const loadBots = useCallback(async () => {
    const list = await api<BotItem[]>("GET", "/api/bots");
    const arr = Array.isArray(list) ? list : [];
    if (arr.length === 0 && !bootstrapped.current) {
      bootstrapped.current = true;
      const created = await api<BotItem>("POST", "/api/bots", MASTER_BOT);
      setBots([created]);
      setSelectedId(created.id);
      return [created];
    }
    setBots(arr);
    return arr;
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const arr = await loadBots();
        if (arr && arr.length && !selectedId) setSelectedId(arr[0].id);
      } catch (e) {
        setError(String(e));
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- thread do bot selecionado (mono chat) -------------------------------
  const loadThread = useCallback(async (botId: string) => {
    setSid(null);
    setMessages([]);
    try {
      const data = await api<{ session_id?: string }>("GET", `/api/bots/${botId}/thread`);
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
      }
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    if (!selectedId) { setSid(null); setMessages([]); return; }
    void loadThread(selectedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages, thinking]);

  // ---- poll de bots trabalhando ------------------------------------------
  useEffect(() => {
    if (bots.length === 0) return;
    const tick = async () => {
      const active = new Set<string>();
      for (const bot of bots) {
        if (!bot.session_id) continue;
        try {
          const r = await api<{ active?: boolean }>("GET", `/api/chat/${bot.session_id}/turn/active`);
          if (r.active) active.add(bot.id);
        } catch { /* ignora */ }
      }
      setBots((prev) => prev.map((x) => ({ ...x, working: active.has(x.id) })));
    };
    const t = setInterval(() => void tick(), 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bots.map((b) => b.session_id).join("|")]);

  function grow() {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(220, el.scrollHeight) + "px";
  }

  async function send() {
    const text = input.trim();
    if (!text || busy || !selected) return;
    setInput("");
    if (composerRef.current) composerRef.current.style.height = "auto";
    setBusy(true);
    setQuotaHit(null);
    setMessages((prev) => [...prev, { role: "user", content: text }, { role: "assistant", content: "" }]);
    try {
      const payload: Record<string, unknown> = { message: text, surface: "web", project_id: selected.id };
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
          setQuotaHit("Quota excedida — aguarde a próxima semana ou use um reset.");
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
      setQuotaHit(String(e));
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

  async function saveBot() {
    if (!editing) return;
    setError("");
    try {
      await api("PATCH", `/api/bots/${editing.id}`, {
        name: editing.name,
        persona: editing.persona,
        icon: editing.icon,
        color: editing.color,
      });
      setEditing(null);
      await loadBots();
    } catch (e) {
      setError(String(e));
    }
  }

  async function deleteBot() {
    if (!deleting) return;
    setError("");
    try {
      await api("DELETE", `/api/bots/${deleting.id}?chats=archive`);
      const wasSelected = deleting.id === selectedId;
      setDeleting(null);
      await loadBots();
      if (wasSelected) {
        setSelectedId(bots.find((b) => b.id !== deleting.id)?.id ?? null);
        setSid(null);
        setMessages([]);
      }
    } catch (e) {
      setError(String(e));
    }
  }

  async function createBot() {
    if (!form.name.trim()) return;
    setError("");
    try {
      const created = await api<BotItem>("POST", "/api/bots", {
        name: form.name.trim(),
        persona: form.persona.trim(),
        icon: form.icon,
        color: form.color,
      });
      setCreating(false);
      setForm({ name: "", persona: "", icon: "Bot", color: COLOR_SET[1] });
      const arr = (await loadBots()) ?? [];
      if (!arr.some((b) => b.id === created.id)) arr.push(created);
      setBots([...arr]);
      setSelectedId(created.id);
    } catch (e) {
      setError(String(e));
    }
  }

  const filtered = bots.filter((b) => {
    const term = search.trim().toLowerCase();
    if (!term) return true;
    return (
      b.name.toLowerCase().includes(term) ||
      b.persona.toLowerCase().includes(term) ||
      (b.lastMessage ?? "").toLowerCase().includes(term)
    );
  });

  const iconBtnFor = (bot: BotItem, size = 18) => (
    <IconByName name={bot.icon || "Sparkles"} size={size} color={bot.color || "#6d4acb"} />
  );

  return (
    <div className="chat-wrap">
      <aside className="chat-sessions">
        <Button
          variant="primary"
          size="compact"
          style={{ width: "100%" }}
          onClick={() => {
            setForm({ name: "", persona: "", icon: "Bot", color: COLOR_SET[1] });
            setCreating(true);
          }}
        >
          + Novo bot
        </Button>
        <Input placeholder="buscar bot…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <div className="bot-list">
          {filtered.map((b) => (
            <div
              key={b.id}
              className={`bot-item ${b.id === selectedId ? "active" : ""}`}
              onClick={() => setSelectedId(b.id)}
            >
              <span className={`bot-avatar ${b.working ? "working" : ""}`} style={{ background: `${b.color || "#6d4acb"}1f`, color: b.color || "#6d4acb" }}>
                {iconBtnFor(b, 16)}
              </span>
              <span className="bot-item-meta">
                <span className="bot-item-name">{b.name}</span>
                <span className="bot-item-last">{b.lastMessage || "novo bot"}</span>
              </span>
              <button
                className="icon-btn bot-more"
                title="menu do bot"
                onClick={(e) => {
                  e.stopPropagation();
                  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                  setMenuBot({ bot: b, top: rect.bottom + 4, left: rect.right - 190 });
                }}
              >
                <MoreHorizontal size={14} />
              </button>
            </div>
          ))}
          {filtered.length === 0 && <p className="muted" style={{ padding: "var(--space-2)" }}>nenhum bot</p>}
        </div>
      </aside>
      <div className="chat-main">
        {quotaHit && <div className="banner">{quotaHit}</div>}
        {error && <div className="banner">{error}</div>}
        {selected && (
          <div className="bot-header">
            <span className={`bot-avatar ${selected.working ? "working" : ""}`} style={{ background: `${selected.color || "#6d4acb"}1f`, color: selected.color || "#6d4acb" }}>
              {iconBtnFor(selected, 16)}
            </span>
            <strong>{selected.name}</strong>
            <span className="muted" style={{ fontSize: 12 }}>mono chat · contexto com backup</span>
            <span style={{ marginLeft: "auto", display: "flex", gap: 4 }}>
              <button
                className="icon-btn"
                title="editar bot"
                onClick={() => setEditing({ ...selected })}
              >
                <Pencil size={14} />
              </button>
              <button
                className="icon-btn"
                title="limpar contexto (arquiva com resumo; consultável via history_recall)"
                onClick={() => void clearContext()}
                disabled={!sid || busy}
              >
                <Eraser size={16} />
              </button>
            </span>
          </div>
        )}
        <div className="messages" ref={scroller}>
          {messages.length === 0 && selected && (
            <p className="muted">
              Conversa com <strong>{selected.name}</strong>. Limpar contexto arquiva
              o conteúdo com resumo — o agente consulta depois via history_recall.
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
          <p className="composer-hint">Enter envia · Shift+Enter quebra linha</p>
          <div className="composer-box">
            <textarea
              ref={composerRef}
              placeholder={selected ? `Fale com ${selected.name}…` : "Pergunte qualquer coisa…"}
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

      {/* menu de contexto do bot */}
      {menuBot && (
        <>
          <div
            style={{ position: "fixed", inset: 0, zIndex: 60 }}
            onMouseDown={() => setMenuBot(null)}
          />
          <div
            className="menu"
            style={{ position: "fixed", top: menuBot.top, left: Math.max(8, menuBot.left), zIndex: 61 }}
          >
            <button
              className="menu-item"
              onClick={() => {
                setEditing({ ...menuBot.bot });
                setMenuBot(null);
              }}
            >
              Editar
            </button>
            <div className="menu-sep" />
            <button
              className="menu-item danger"
              onClick={() => {
                setDeleting(menuBot.bot);
                setMenuBot(null);
              }}
            >
              Apagar
            </button>
          </div>
        </>
      )}

      {/* ---- dialog: criar/editar bot ---- */}
      <Dialog
        open={creating || editing !== null}
        title={editing ? `Editar ${editing.name}` : "Novo bot"}
        onClose={() => { setCreating(false); setEditing(null); }}
        actions={
          <>
            <Button variant="ghost" onClick={() => { setCreating(false); setEditing(null); }}>Cancelar</Button>
            <Button variant="primary" onClick={() => (editing ? void saveBot() : void createBot())} disabled={!form.name.trim()}>
              {editing ? "Salvar" : "Criar bot"}
            </Button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          <Input label="Nome do bot" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="ex.: Pesquisador" />
          <Input
            label="Instruções (persona)"
            value={form.persona}
            onChange={(e) => setForm({ ...form, persona: e.target.value })}
            placeholder="ex.: pesquisador meticuloso que cita fontes"
        />
          <div>
            <span className="t-label-caps">Avatar (ícone)</span>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
              {ICON_SET.map((n) => (
                <button
                  key={n}
                  className={`icon-btn ${form.icon === n ? "active" : ""}`}
                  style={form.icon === n ? { background: "var(--selected)", color: "var(--accent)" } : undefined}
                  onClick={() => setForm({ ...form, icon: n })}
                  title={n}
                >
                  <IconByName name={n} />
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="t-label-caps">Cor</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
              {COLOR_SET.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 24, height: 24, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "none", cursor: "pointer" }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
          </div>
        </div>
      </Dialog>

      <ConfirmDialog
        open={deleting !== null}
        title={`Apagar ${deleting?.name ?? ""}?`}
        message="As conversas do bot serão arquivadas (o conteúdo permanece no vault/banco). Essa ação não pode ser desfeita."
        confirmLabel="Apagar bot"
        destructive
        onConfirm={() => void deleteBot()}
        onClose={() => setDeleting(null)}
      />
    </div>
  );
}
