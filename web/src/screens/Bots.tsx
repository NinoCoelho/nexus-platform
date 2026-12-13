import { useCallback, useEffect, useState } from "react";
import {
  Bot, Brain, Code, Book, Sparkles, Search, Mail, CalendarDays,
  PenLine, Briefcase, GraduationCap, Heart, MessageSquare,
} from "lucide-react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import type { BotRef } from "./BotChat";

export type Bot = BotRef & {
  handle: string;
  persona: string;
  description: string;
  session_id: string;
  lastMessage?: string;
  working?: boolean;
};

const ICON_SET = [
  "Bot", "Brain", "Code", "Book", "Sparkles", "Search", "Mail", "CalendarDays",
  "PenLine", "Briefcase", "GraduationCap", "Heart", "MessageSquare",
] as const;

const COLOR_SET = ["#6d4acb", "#1d4ed8", "#0f766e", "#b45309", "#b91c1c", "#be185d"];

function IconByName({ name, size = 18, color }: { name: string; size?: number; color?: string }) {
  const set = { Bot, Brain, Code, Book, Sparkles, Search, Mail, CalendarDays, PenLine, Briefcase, GraduationCap, Heart, MessageSquare } as const;
  const Cmp = (set as Record<string, typeof Bot>)[name] ?? Bot;
  return <Cmp size={size} color={color} />;
}

export default function Bots({ onOpenBot }: { onOpenBot: (bot: Bot) => void }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [persona, setPersona] = useState("");
  const [icon, setIcon] = useState<string>("Bot");
  const [color, setColor] = useState<string>(COLOR_SET[0]);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const list = await api<Bot[]>("GET", "/api/bots");
      setBots(Array.isArray(list) ? list : []);
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  // início da última conversa de cada bot (última mensagem do thread)
  useEffect(() => {
    let cancelled = false;
    (async () => {
      for (const bot of bots) {
        if (!bot.session_id || bot.lastMessage) continue;
        try {
          const detail = await api<{ messages?: { role: string; content: string }[] }>(
            "GET",
            `/api/sessions/${bot.session_id}`,
          );
          if (cancelled) return;
          const msgs = detail.messages ?? [];
          const last = msgs[msgs.length - 1];
          setBots((prev) =>
            prev.map((x) =>
              x.id === bot.id
                ? { ...x, lastMessage: last ? String(last.content).slice(0, 90) : "" }
                : x,
            ),
          );
        } catch {
          /* sem thread ainda */
        }
      }
    })();
    return () => { cancelled = true; };
  }, [bots]);

  // bots com turno em execução (ícone animado)
  useEffect(() => {
    const tick = async () => {
      const active = new Set<string>();
      for (const bot of bots) {
        if (!bot.session_id) continue;
        try {
          const r = await api<{ active?: boolean }>(
            "GET",
            `/api/chat/${bot.session_id}/turn/active`,
          );
          if (r.active) active.add(bot.id);
        } catch { /* ignora */ }
      }
      setBots((prev) => prev.map((x) => ({ ...x, working: active.has(x.id) })));
    };
    const t = setInterval(() => void tick(), 3000);
    void tick();
    return () => clearInterval(t);
  }, [bots]);

  async function create() {
    if (!name.trim()) return;
    setError("");
    try {
      const created = await api<Bot>("POST", "/api/bots", {
        name: name.trim(),
        persona: persona.trim(),
        icon,
        color,
      });
      setCreating(false);
      setName("");
      setPersona("");
      void refresh();
      onOpenBot(created);
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <div className="placeholder" style={{ padding: "var(--space-6)", display: "flex", flexDirection: "column", gap: "var(--space-5)", alignItems: "stretch" }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Bots</h2>
        <Button variant="primary" size="compact" onClick={() => setCreating((v) => !v)}>+ Novo bot</Button>
      </div>
      <p className="muted" style={{ margin: 0 }}>
        Mono chat por bot — um thread contínuo, persona própria, contexto com
        backup (limpar contexto arquiva com resumo e o agente consulta via
        history_recall).
      </p>
      {creating && (
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          <Input label="Nome do bot" value={name} onChange={(e) => setName(e.target.value)} placeholder="ex.: Pesquisador" />
          <Input label="Persona (como ele deve se comportar)" value={persona} onChange={(e) => setPersona(e.target.value)} placeholder="ex.: pesquisador meticuloso que cita fontes" />
          <div>
            <span className="t-label-caps">Ícone</span>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
              {ICON_SET.map((n) => (
                <button
                  key={n}
                  className={`icon-btn ${icon === n ? "active" : ""}`}
                  style={icon === n ? { background: "var(--selected)", color: "var(--accent)" } : undefined}
                  onClick={() => setIcon(n)}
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
                  onClick={() => setColor(c)}
                  style={{
                    width: 24, height: 24, borderRadius: "50%", background: c,
                    border: color === c ? "2px solid var(--text)" : "none", cursor: "pointer",
                  }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
          </div>
          <div className="row">
            <Button variant="primary" size="compact" onClick={() => void create()} disabled={!name.trim()}>Criar bot</Button>
            <Button variant="ghost" size="compact" onClick={() => setCreating(false)}>Cancelar</Button>
          </div>
          {error && <p className="error">{error}</p>}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: "var(--space-4)" }}>
        {bots.map((b) => (
          <button
            key={b.id}
            className="card interactive"
            style={{ textAlign: "left", display: "flex", flexDirection: "column", gap: "var(--space-2)", alignItems: "flex-start" }}
            onClick={() => onOpenBot(b)}
          >
            <span
              className={`bot-avatar ${b.working ? "working" : ""}`}
              style={{ background: `${b.color || "#6d4acb"}1f`, color: b.color || "#6d4acb", width: 48, height: 48, borderRadius: 12, display: "grid", placeItems: "center" }}
            >
              <IconByName name={b.icon || "Bot"} size={24} />
            </span>
            <span style={{ fontWeight: 600, fontSize: 14 }}>{b.name}</span>
            <span className="muted" style={{ fontSize: 12, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
              {b.lastMessage || b.persona || b.description || `@${b.handle}`}
            </span>
          </button>
        ))}
        {bots.length === 0 && !creating && (
          <p className="muted" style={{ margin: 0 }}>Nenhum bot ainda — crie o primeiro.</p>
        )}
      </div>
    </div>
  );
}
