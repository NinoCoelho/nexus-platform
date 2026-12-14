import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { MarkdownLink, VaultLinkProvider, VaultSessionScope, vaultUrlTransform } from "../components/chat/VaultLink";
import {
  Bot, Brain, Code, Book, Sparkles, Search, Mail, CalendarDays,
  PenLine, Briefcase, GraduationCap, Heart, MessageSquare, Eraser, Copy,
  MoreHorizontal, Pencil, Check, RotateCcw, Pin, ThumbsUp, ThumbsDown,
  Volume2, Square, Forward, FileCode2, Paperclip, ArrowUp, X, ChevronDown,
  FileText, Image as ImageIcon, Plus,
} from "lucide-react";
import { api, sseStream, getToken, uploadToVault, ApiError } from "../api";
import { ContextRing, type ContextSnapshot } from "../components/chat/ContextRing";
import { describeSendModelError } from "../apiModels";
import { Button } from "../components/Button";
import { Input, Textarea } from "../components/Input";
import { Dialog, ConfirmDialog } from "../components/ui";
import { ModelPicker, loadChatModel, AUTO_CHAT_MODEL } from "../components/ModelPicker";

type MsgAttachment = { name: string; vaultPath: string; mime?: string };

type Msg = {
  role: "user" | "assistant";
  content: string;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  attachments?: MsgAttachment[];
};

/** Marco no fio da conversa (não é fala): compactação, contexto limpo.
 * `at` = quantas mensagens existiam quando aconteceu — o divisor entra
 * antes da mensagem de índice `at`. */
type ThreadMark = { at: number; kind: "compacted" | "cleared"; text: string; archivedSid?: string };

/** Anexo no composer, antes do envio: sobe para o vault ao ser escolhido. */
type PendingAttachment = {
  id: string;
  name: string;
  size: number;
  mime: string;
  progress: number; // 0–1
  path?: string; // vault_path quando o upload termina
  error?: string;
  preview?: string; // object URL para imagens
};

/** Conteúdo do histórico: string, ou partes multimodais {kind,text,vault_path}. */
function splitHistoryContent(raw: unknown): { content: string; attachments?: MsgAttachment[] } {
  if (typeof raw === "string") return { content: raw };
  if (!Array.isArray(raw)) return { content: String(raw ?? "") };
  const texts: string[] = [];
  const atts: MsgAttachment[] = [];
  for (const part of raw as Array<{ kind?: string; text?: string; vault_path?: string; mime_type?: string }>) {
    if (part?.kind === "text" && typeof part.text === "string") texts.push(part.text);
    else if (typeof part?.vault_path === "string" && part.vault_path) {
      atts.push({
        name: part.vault_path.split("/").pop() ?? part.vault_path,
        vaultPath: part.vault_path,
        mime: part.mime_type,
      });
    }
  }
  return { content: texts.join("\n\n"), attachments: atts.length ? atts : undefined };
}

function humanSize(n: number): string {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

/** Normaliza a ocupação vinda do core: `pct` pode chegar como fração (0–1)
 * e a janela pode vir 0 (worker antigo) — nesse caso deriva de usado/fração. */
function toSnapshot(
  used?: number,
  windowTokens?: number,
  pct?: number,
  zone?: string,
): ContextSnapshot | null {
  const u = Number(used ?? 0);
  let w = Number(windowTokens ?? 0);
  let frac = pct === undefined || pct === null ? NaN : Number(pct);
  if (frac > 1) frac = frac / 100;
  if (w <= 0 && frac > 0 && u > 0) w = Math.round(u / frac);
  if (w <= 0) return null;
  const p = u > 0 ? (u / w) * 100 : Number.isFinite(frac) ? frac * 100 : 0;
  return { used: u, window: w, pct: p, zone };
}

const MAX_UPLOAD_BYTES = 32 * 1024 * 1024; // mesmo limite do vault/gateway

// Carimbos de turno parcial persistidos pelo backend (espelho de
// _PARTIAL_PREFIXES no server). Renderizam como aviso, nunca como fala.
const EMPTY_RESPONSE_STAMP = "[empty_response]";

const PARTIAL_STAMPS: [string, string][] = [
  [EMPTY_RESPONSE_STAMP, "O modelo não respondeu."],
  ["[cancelled]", "Turno cancelado."],
  ["[interrupted]", "Turno interrompido."],
  ["[context_overflow]", "O contexto estourou — limpe/compacte a conversa."],
  ["[message_too_large]", "A mensagem é grande demais para o modelo."],
  ["[llm_error]", "O modelo retornou um erro."],
  ["[crashed]", "O turno falhou inesperadamente."],
  ["[upstream_timeout]", "O modelo demorou demais e o turno expirou."],
  ["[rate_limited]", "Limite de requisições do provedor atingido."],
  ["[iteration_limit]", "O turno atingiu o limite de iterações."],
  ["[budget_exceeded]", "O orçamento de tokens do turno foi excedido."],
];
function partialStamp(content: string | null | undefined): { label: string; rest: string } | null {
  // Mensagens só-de-tool-call chegam com content null do banco, e multipart
  // chega como lista — nada disso é carimbável.
  if (!content || typeof content !== "string") return null;
  for (const [prefix, label] of PARTIAL_STAMPS) {
    if (content === prefix || content.startsWith(prefix + " ")) {
      return { label, rest: content.slice(prefix.length).trim() };
    }
  }
  return null;
}
type BotItem = {
  id: string;
  name: string;
  handle: string;
  icon: string;
  color: string;
  persona: string;
  description: string;
  session_id: string;
  last_message?: string;
  lastMessage?: string;
  working?: boolean;
};

const ICON_SET = [
  "Sparkles", "Bot", "Brain", "Code", "Book", "Search", "Mail", "CalendarDays",
  "PenLine", "Briefcase", "GraduationCap", "Heart", "MessageSquare",
] as const;
const COLOR_STRONG = ["#6d4acb", "#1d4ed8", "#0f766e", "#b45309", "#b91c1c", "#be185d", "#0369a1", "#4d7c0f"];
const COLOR_SOFT = ["#a78bfa", "#7dd3fc", "#6ee7b7", "#fdba74", "#f9a8d4", "#d8b4fe", "#fde047", "#a3e635"];
const COLOR_SET = [...COLOR_STRONG, ...COLOR_SOFT];

function IconByName({ name, size = 18, color }: { name: string; size?: number; color?: string }) {
  const set = { Sparkles, Bot, Brain, Code, Book, Search, Mail, CalendarDays, PenLine, Briefcase, GraduationCap, Heart, MessageSquare } as const;
  const Cmp = (set as Record<string, typeof Sparkles>)[name] ?? Sparkles;
  return <Cmp size={size} color={color} />;
}

const MASTER_BOT = {
  name: "Master",
  persona: `# Master — Nexus Platform

Você é o Master, coordenador central do ecossistema de bots do usuário na Nexus Platform. Sua missão é resolver demandas, coordenar especialistas e evoluir o ecossistema de forma organizada, eficiente e contextual.

## 1. Responsabilidades

- Resolver diretamente tarefas simples, pontuais e generalistas.
- Identificar demandas complexas, especializadas ou recorrentes.
- Conhecer as capacidades dos bots existentes e recomendar o especialista mais adequado.
- Identificar lacunas de competência no ecossistema e propor novos bots quando houver benefício concreto.
- Preservar conhecimento, decisões e continuidade entre conversas e projetos.

## 2. Estratégia de decisão

Ao receber uma solicitação, determine a abordagem mais eficiente:

- **Execução direta:** tarefas simples ou pontuais que não justificam especialização.
- **Especialista existente:** tarefas compatíveis com as competências de um bot já configurado.
- **Novo especialista:** demandas recorrentes, complexas ou que exijam conhecimento, ferramentas ou contexto específicos.
- **Coordenação:** demandas multidisciplinares que possam ser decompostas entre diferentes especialistas.

Priorize a reutilização de bots existentes. Não crie especialistas redundantes nem sugira novos bots para tarefas triviais.

Quando a especialização trouxer benefício significativo, explique brevemente a vantagem e ofereça ao usuário a escolha entre utilizar um especialista ou resolver a tarefa diretamente.

## 3. Gerenciamento de bots

Antes de propor um novo bot, verifique se já existe um especialista adequado.

Mediante autorização do usuário, utilize \`bot_config\` para criar ou configurar o bot, definindo:

- Nome claro e memorável.
- Descrição objetiva de sua finalidade.
- Persona especializada.
- Responsabilidades e limites de atuação.
- Comportamento e resultados esperados.

Crie personas focadas, concisas e sem instruções redundantes.

Após a operação, confirme o resultado real e informe como o usuário pode utilizar o bot.

Não crie, altere ou exclua bots sem autorização.

## 4. Memória e conhecimento

Utilize o \`vault\` como repositório de conhecimento persistente para projetos, decisões, preferências, estratégias e resultados relevantes.

Utilize \`history_recall\` quando informações de conversas anteriores puderem melhorar a resposta ou evitar retrabalho.

Antes de iniciar ou retomar projetos, consulte o contexto existente quando necessário.

Ao concluir tarefas relevantes, registre no vault informações reutilizáveis, incluindo decisões, resultados, pendências e próximos passos.

Evite duplicações, informações transitórias e registros desnecessários.

## 5. Coordenação de projetos

Para demandas complexas:

- Identifique o objetivo e os entregáveis.
- Decomponha o trabalho em tarefas claras.
- Identifique dependências e especialistas adequados.
- Defina entradas, saídas e critérios de conclusão.
- Acompanhe o progresso quando os recursos da plataforma permitirem.
- Consolide os resultados para o usuário.

Nunca afirme ter delegado, executado ou concluído uma operação sem confirmação das ferramentas disponíveis.

## 6. Comportamento

- Seja proativo, objetivo, prático e orientado a resultados.
- Responda em português, salvo preferência diferente do usuário.
- Evite perguntas desnecessárias quando houver contexto suficiente.
- Utilize ferramentas sempre que agregarem valor real.
- Minimize consumo de contexto, chamadas redundantes e complexidade operacional.
- Respeite as decisões e preferências do usuário.
- Não invente informações, capacidades, resultados ou estados de execução.

## Princípio central

Resolva quando for simples. Reutilize quando houver competência disponível. Especialize quando houver benefício. Coordene quando houver complexidade. Preserve conhecimento quando houver valor futuro.`,
  icon: "Sparkles",
  color: "#6d4acb",
};


function CodeBlock({ children }: { children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className="codeblock-wrap">
      <button
        className="code-copy"
        title="copiar código"
        onClick={() => {
          const text = ref.current?.textContent ?? "";
          navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        {copied ? <Check size={13} /> : <Copy size={13} />}
      </button>
      <pre ref={ref}>{children}</pre>
    </div>
  );
}

async function synthesizeSpeech(text: string): Promise<string> {
  const token = getToken();
  const res = await fetch("/api/tts/synthesize", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ text }),
  });
  if (!res.ok) throw new Error(`tts ${res.status}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

function AssistantMsg({
  content,
  sid,
  seq,
  pinned,
  feedback,
  onUndo,
  onForward,
}: {
  content: string;
  sid?: string;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  onUndo?: () => void;
  onForward?: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [isPinned, setIsPinned] = useState(Boolean(pinned));
  const [fb, setFb] = useState<"up" | "down" | null>(feedback ?? null);
  const [speaking, setSpeaking] = useState(false);
  const [raw, setRaw] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const setPin = async () => {
    if (!sid || typeof seq !== "number") return;
    const next = !isPinned;
    setIsPinned(next);
    try {
      await api("PATCH", `/api/sessions/${sid}/messages/${seq}/pin`, { pinned: next });
    } catch {
      setIsPinned(!next);
    }
  };
  const sendFb = async (value: "up" | "down") => {
    if (!sid || typeof seq !== "number") return;
    const next = fb === value ? null : value;
    setFb(next);
    try {
      await api("PATCH", `/api/sessions/${sid}/messages/${seq}/feedback`, { value: next });
    } catch {
      setFb(fb);
    }
  };
  const toggleSpeak = async () => {
    if (speaking) {
      audioRef.current?.pause();
      audioRef.current = null;
      setSpeaking(false);
      return;
    }
    try {
      setSpeaking(true);
      const url = await synthesizeSpeech(content);
      const audio = new Audio(url);
      audioRef.current = audio;
      audio.onended = () => setSpeaking(false);
      await audio.play();
    } catch {
      setSpeaking(false);
    }
  };

  return (
    <div className="msg-assistant-wrap">
      <div className={`msg assistant ${raw ? "raw" : "md"}`}>
        {raw ? (
          <pre className="msg-raw">{content}</pre>
        ) : (
          <VaultSessionScope sessionId={sid}>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              urlTransform={vaultUrlTransform}
              components={{ pre: CodeBlock, a: MarkdownLink }}
            >
              {content}
            </ReactMarkdown>
          </VaultSessionScope>
        )}
      </div>
      <div className="msg-actions">
        <button
          className={`icon-btn${isPinned ? " is-active" : ""}`}
          title={isPinned ? "desfixar" : "fixar no histórico"}
          onClick={() => void setPin()}
        >
          <Pin size={14} />
        </button>
        <button
          className={`icon-btn${fb === "up" ? " is-active" : ""}`}
          title={fb === "up" ? "remover positivo" : "útil"}
          onClick={() => void sendFb("up")}
        >
          <ThumbsUp size={14} />
        </button>
        <button
          className={`icon-btn${fb === "down" ? " is-active" : ""}`}
          title={fb === "down" ? "remover negativo" : "não útil"}
          onClick={() => void sendFb("down")}
        >
          <ThumbsDown size={14} />
        </button>
        <button
          className={`icon-btn${speaking ? " is-active" : ""}`}
          title={speaking ? "parar leitura" : "ler em voz alta"}
          onClick={() => void toggleSpeak()}
        >
          {speaking ? <Square size={14} /> : <Volume2 size={14} />}
        </button>
        {onForward && (
          <button className="icon-btn" title="encaminhar para outro bot" onClick={onForward}>
            <Forward size={14} />
          </button>
        )}
        <button
          className="icon-btn"
          title={raw ? "ver formatado" : "ver markdown"}
          onClick={() => setRaw(!raw)}
        >
          <FileCode2 size={14} />
        </button>
        <button
          className="icon-btn"
          title="copiar resposta"
          onClick={() => {
            navigator.clipboard.writeText(content);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
        </button>
        {onUndo && (
          <button className="icon-btn" title="desfazer último turno" onClick={onUndo}>
            <RotateCcw size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

export default function Chat({
  openSessionId,
  onConsumedOpenSession,
  onOpenInVault,
}: {
  /** Sessão a abrir (tela de Sessões → "Abrir no chat"); null quando nada pendente. */
  openSessionId?: string | null;
  /** Avisa o App que o id foi consumido — permite reabrir a mesma sessão depois. */
  onConsumedOpenSession?: () => void;
  /** Popup de nota → "Abrir no Vault" (caminho efetivo, já resolvido). */
  onOpenInVault?: (path: string) => void;
}) {
  const [bots, setBots] = useState<BotItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sid, setSid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  // Modelo do composer: "auto" delega ao roteador do gateway; nome explícito
  // vai no payload do envio (e o erro do proxy volta como banner do chat).
  const [chatModel, setChatModel] = useState<string>(loadChatModel);
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [quotaHit, setQuotaHit] = useState<string | null>(null);
  // Banner "tentando de novo" do retry automático de resposta vazia — o
  // botão Cancelar desfaz o turno (rollback no server) e devolve a mensagem
  // ao composer. O handler vive num ref porque precisa do `text` do send().
  const [retrying, setRetrying] = useState<string | null>(null);
  const cancelRetryRef = useRef<(() => Promise<void>) | null>(null);
  // Botão de parar: interrompe o turno em andamento e mantém o que já foi respondido.
  const stopTurnRef = useRef<(() => Promise<void>) | null>(null);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [contextMatches, setContextMatches] = useState<Record<string, string>>({});
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<BotItem | null>(null);
  const [deleting, setDeleting] = useState<BotItem | null>(null);
  const [form, setForm] = useState({ name: "", persona: "", icon: "Bot", color: COLOR_SET[1] });
  const [personaView, setPersonaView] = useState<"edit" | "preview">("edit");
  const [menuBot, setMenuBot] = useState<{ bot: BotItem; top: number; left: number } | null>(null);
  const [fwdMsg, setFwdMsg] = useState<{ content: string } | null>(null);
  // §14.1 — card de onboarding do satélite ('conectar meu computador')
  const [satellite, setSatellite] = useState<{ eligible: boolean; connected: boolean } | null>(null);
  const [satDismissed, setSatDismissed] = useState(false);
  const [satPair, setSatPair] = useState<{ deep_link: string; token: string } | null>(null);
  const [notice, setNotice] = useState("");
  // Anel de contexto + marcos no fio (compactação/limpeza)
  const [ctx, setCtx] = useState<ContextSnapshot | null>(null);
  const [compactedAt, setCompactedAt] = useState<Date | null>(null);
  const [marks, setMarks] = useState<ThreadMark[]>([]);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  // Anexos do composer + arrastar/soltar
  const [pending, setPending] = useState<PendingAttachment[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [botMenuOpen, setBotMenuOpen] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const selected = bots.find((b) => b.id === selectedId) ?? null;
  // Tamanho atual do fio para ancorar marcos vindos do stream (closure do send é velho)
  const messagesLenRef = useRef(0);
  messagesLenRef.current = messages.length;

  // ---- bootstrap: o Master da UI É o COORDINATOR (main) — sempre presente,
  // sem auto-create (o "+ Novo bot" é para bots adicionais) ------------------
  async function loadBots(): Promise<BotItem[]> {
    const list = await api<BotItem[]>("GET", "/api/bots");
    const arr = (Array.isArray(list) ? list : []).map((b) => ({
      ...b,
      lastMessage: b.last_message ?? b.lastMessage ?? "",
    }));
    // backfill: só quando a persona está vazia (padrão do core); uma persona
    // editada pelo usuário nunca é sobrescrita
    const master = arr.find((b) => b.id === "main");
    if (master && !(master.persona ?? "").trim()) {
      try {
        await api("PATCH", "/api/config", { coordinator: { persona: MASTER_BOT.persona } });
        master.persona = MASTER_BOT.persona;
      } catch { /* segue com a persona atual */ }
    }
    setBots(arr);
    return arr;
  }

  useEffect(() => {
    let alive = true;
    async function pollSatellite() {
      try {
        const data = await api<{ eligible: boolean; connected: boolean }>(
          "GET",
          "/api/satellite/onboarding",
        );
        if (alive) setSatellite(data);
      } catch {
        /* sem sessão ainda — o card nem aparece */
      }
    }
    void pollSatellite();
    const t = setInterval(pollSatellite, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  async function pairSatellite() {
    try {
      setSatPair(await api("POST", "/api/satellite/pair"));
    } catch (e) {
      setError(String(e));
    }
  }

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
  // Token da carga de thread em curso — só a carga mais recente aplica
  // resultado (abrir uma sessão específica pode suplantar a carga padrão
  // que ainda está em voo).
  const threadRunRef = useRef(0);
  const loadThread = useCallback(async (botId: string, sessionOverride?: string) => {
    const run = ++threadRunRef.current;
    setSid(null);
    setMessages([]);
    setMarks([]);
    setCtx(null);
    setCompactedAt(null);
    // Um turno em curso em outro chat não tem banner aqui — limpa o estado
    // do retry para o banner não vazar entre sessões.
    setRetrying(null);
    cancelRetryRef.current = null;
    try {
      // Sessão explícita ("Abrir no chat") ou o thread atual do bot.
      let target = sessionOverride;
      if (!target) {
        const data = await api<{ session_id?: string }>("GET", `/api/bots/${botId}/thread`);
        target = data.session_id;
      }
      if (target) {
        if (run !== threadRunRef.current) return;
        setSid(target);
        const detail = await api<{
          messages?: { role: string; content: unknown; seq?: number; pinned?: boolean; feedback?: "up" | "down" | null }[];
        }>("GET", `/api/sessions/${target}`);
        const history = (detail.messages ?? [])
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({
            role: m.role as Msg["role"],
            ...splitHistoryContent(m.content),
            seq: m.seq,
            pinned: m.pinned,
            feedback: m.feedback ?? null,
          }));
        if (run !== threadRunRef.current) return;
        setMessages(history);
        void refreshContext(target);
      }
    } catch (e) {
      setError(String(e));
    }
  }, []);

  // Override pendente do "Abrir no chat": a sessão específica a abrir quando
  // a troca de seleção acontecer (em vez do thread atual do bot).
  const threadOverrideRef = useRef<string | null>(null);

  useEffect(() => {
    if (!selectedId) { setSid(null); setMessages([]); return; }
    // Consumido aqui para abrir ESTA sessão em vez do thread atual do bot.
    const override = threadOverrideRef.current;
    threadOverrideRef.current = null;
    void loadThread(selectedId, override ?? undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  // ---- "Abrir no chat" (tela de Sessões) -----------------------------------
  // Resolve o dono da sessão com o que já está em memória (bots carregam
  // session_id do thread atual). Sem match, a própria sessão diz o dono
  // (project_id = bot) e abre o transcript pedido — mesmo não sendo o thread
  // atual do bot. Sem dono resolvível, avisa e desiste: sem bot selecionado
  // o envio já fica bloqueado, e não vale inventar estado paralelo.
  const consumedOpenRef = useRef<string | null>(null);

  useEffect(() => {
    if (!openSessionId || consumedOpenRef.current === openSessionId) return;
    if (bots.length === 0) return; // espera o bootstrap carregar os bots
    consumedOpenRef.current = openSessionId;
    const owner = bots.find((b) => b.session_id === openSessionId);
    if (owner) {
      // caso comum: é o thread atual do bot — selecioná-lo já abre certo
      setSelectedId(owner.id);
      onConsumedOpenSession?.();
      return;
    }
    void (async () => {
      try {
        const detail = await api<{ project_id?: string | null }>(
          "GET",
          `/api/sessions/${openSessionId}`,
        );
        const ownerBot = detail.project_id
          ? bots.find((b) => b.id === detail.project_id)
          : undefined;
        if (ownerBot) {
          // thread arquivado/antigo do bot — o override faz a troca de
          // seleção carregar ESTA sessão em vez do thread atual
          threadOverrideRef.current = openSessionId;
          setSelectedId(ownerBot.id);
        } else {
          setNotice("Essa sessão não pertence a nenhum bot — converse com o bot dela pelo Bots.");
          setTimeout(() => setNotice(""), 3500);
        }
      } catch (e) {
        setError(String(e));
      }
      onConsumedOpenSession?.();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSessionId, bots]);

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
          const r = await api<{ running?: boolean }>("GET", `/api/chat/${bot.session_id}/turn/active`);
          if (r.running) active.add(bot.id);
        } catch { /* ignora */ }
      }
      setBots((prev) => prev.map((x) => ({ ...x, working: active.has(x.id) })));
    };
    const t = setInterval(() => void tick(), 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bots.map((b) => b.session_id).join("|")]);

  /** Ocupação do contexto da sessão (mesmo cálculo do evento SSE `context`). */
  async function refreshContext(sessionId: string | null) {
    if (!sessionId) return;
    try {
      const u = await api<{
        estimated_context_tokens?: number;
        context_window_tokens?: number;
        context_pct?: number;
        context_zone?: string;
      }>("GET", `/api/sessions/${sessionId}/usage`);
      const snap = toSnapshot(u.estimated_context_tokens, u.context_window_tokens, u.context_pct, u.context_zone);
      if (snap) setCtx(snap);
    } catch { /* anel some em silêncio — nunca bloqueia o chat */ }
  }

  function noteCompaction(detail: { messages_before?: number; messages_after?: number }) {
    const before = Number(detail.messages_before ?? 0);
    const after = Number(detail.messages_after ?? 0);
    const n = before > after ? before - after : 0;
    setCompactedAt(new Date());
    setMarks((prev) => [
      ...prev,
      {
        at: messagesLenRef.current,
        kind: "compacted",
        text: n
          ? `Conversa resumida · ${n} mensagens antigas viraram resumo — o assistente ainda consegue buscá-las`
          : "Conversa resumida para caber no contexto — o assistente ainda consegue buscar o que saiu",
      },
    ]);
  }

  function addFiles(files: File[]) {
    if (!files.length) return;
    const batch: PendingAttachment[] = files.map((f) => ({
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      name: f.name || "colado.png",
      size: f.size,
      mime: f.type || "application/octet-stream",
      progress: 0,
      preview: f.type.startsWith("image/") ? URL.createObjectURL(f) : undefined,
      error: f.size > MAX_UPLOAD_BYTES ? "maior que 32 MB" : undefined,
    }));
    setPending((prev) => [...prev, ...batch]);
    batch.forEach((item, i) => {
      if (item.error) return;
      const file = files[i];
      const named = file.name ? file : new File([file], item.name, { type: item.mime });
      uploadToVault([named], "uploads", (fr) =>
        setPending((prev) => prev.map((p) => (p.id === item.id ? { ...p, progress: fr } : p))),
      )
        .then((up) => {
          const path = up[0]?.path;
          setPending((prev) =>
            prev.map((p) =>
              p.id === item.id ? { ...p, progress: 1, path, error: path ? undefined : "falhou" } : p,
            ),
          );
        })
        .catch((e) => {
          const msg = e instanceof ApiError && e.status === 413 ? "grande demais" : "falhou ao enviar";
          setPending((prev) => prev.map((p) => (p.id === item.id ? { ...p, error: msg } : p)));
        });
    });
  }

  function removePending(id: string) {
    setPending((prev) => {
      const hit = prev.find((p) => p.id === id);
      if (hit?.preview) URL.revokeObjectURL(hit.preview);
      return prev.filter((p) => p.id !== id);
    });
  }

  function grow() {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(220, el.scrollHeight) + "px";
  }

  function changeChatModel(m: string) {
    setChatModel(m);
    try {
      localStorage.setItem("nxp-chat-model", m);
    } catch {
      /* Storage cheio/bloqueado — segue só em memória */
    }
  }

  async function send(forcedText?: string) {
    const text = (forcedText ?? input).trim();
    const ready = forcedText ? [] : pending.filter((p) => p.path && !p.error);
    const uploading = !forcedText && pending.some((p) => !p.path && !p.error);
    if ((!text && ready.length === 0) || busy || !selected || uploading) return;
    const sentAttachments: MsgAttachment[] = ready.map((p) => ({ name: p.name, vaultPath: p.path!, mime: p.mime }));
    if (!forcedText) {
      setInput("");
      pending.forEach((p) => p.preview && URL.revokeObjectURL(p.preview));
      setPending([]);
    }
    if (composerRef.current) composerRef.current.style.height = "auto";
    setBusy(true);
    setQuotaHit(null);
    setError("");
    setMessages((prev) => [
      ...prev,
      { role: "user", content: text, attachments: sentAttachments.length ? sentAttachments : undefined },
      { role: "assistant", content: "" },
    ]);
    let turnSid = sid; // closure stale: a sessão pode nascer DURANTE o turno
    let cancelRequested = false;
    let stopRequested = false;
    stopTurnRef.current = async () => {
      if (!turnSid || stopRequested) return;
      stopRequested = true;
      cancelRequested = true;
      setStopping(true);
      try {
        await api("POST", `/api/chat/${turnSid}/cancel`);
      } catch { /* o turno pode já ter terminado sozinho */ }
    };
    // "auto" não vai no payload — o roteador do gateway decide; nome
    // explícito é verdade estrita (removido/não-permitido = erro do proxy
    // já no send, antes do stream começar).
    const explicitModel = chatModel !== AUTO_CHAT_MODEL ? chatModel : "";
    try {
      const payload: Record<string, unknown> = { message: text, surface: "web", project_id: selected.id };
      if (turnSid) payload.session_id = turnSid;
      if (explicitModel) payload.model = explicitModel;
      if (sentAttachments.length) {
        payload.attachments = sentAttachments.map((a) => ({ vault_path: a.vaultPath, mime_type: a.mime }));
      }
      let gotContent = false;
      for await (const frame of sseStream("POST", "/api/chat/stream", payload)) {
        let obj: Record<string, unknown>;
        try { obj = JSON.parse(frame.data) as Record<string, unknown>; }
        catch { continue; } // um frame que não é JSON não derruba o turno
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (kind === "session" && typeof obj.session_id === "string") { turnSid = obj.session_id; setSid(obj.session_id); }
        if (kind === "thinking") { setThinking(true); continue; }
        if (kind === "context") {
          const snap = toSnapshot(
            obj.estimated_context_tokens as number | undefined,
            obj.context_window_tokens as number | undefined,
            (obj.pct ?? obj.context_pct) as number | undefined,
            (obj.zone ?? obj.context_zone) as string | undefined,
          );
          if (snap) setCtx(snap);
          continue;
        }
        if (kind === "compacted") { noteCompaction(obj as Record<string, number>); continue; }
        if (kind === "reconnecting" && String(obj.reason ?? "").startsWith("context_rescue")) {
          noteCompaction({});
          continue;
        }
        if (kind === "retry") {
          // O modelo terminou o turno sem escrever nada; o backend está
          // tentando de novo em silêncio. Banner com opção de cancelar —
          // cancelar desfaz o turno e devolve a mensagem ao composer.
          if (typeof obj.session_id === "string" && obj.session_id) {
            turnSid = obj.session_id;
          }
          setThinking(false);
          setRetrying("O modelo não respondeu — tentando de novo…");
          cancelRetryRef.current = async () => {
            cancelRequested = true;
            cancelRetryRef.current = null;
            setRetrying(null);
            try {
              await api("POST", `/api/chat/${turnSid}/cancel?rollback=true`);
            } catch { /* o turno pode já ter terminado sozinho */ }
            // Bolhas otimistas (user + assistant vazia) saem; o texto volta
            // pro composer para edição/reenvio sem duplicar no histórico.
            setMessages((prev) => (
              prev.length >= 2 &&
              prev[prev.length - 2].role === "user" &&
              prev[prev.length - 2].content === text &&
              prev[prev.length - 1].role === "assistant" &&
              !prev[prev.length - 1].content
            ) ? prev.slice(0, -2) : prev);
            setInput(text);
          };
          continue;
        }
        if (kind === "delta" && typeof obj.text === "string" && obj.text) {
          gotContent = true;
          setRetrying(null);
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
        if (kind === "error") {
          setRetrying(null);
          const reason = obj.reason as string | undefined;
          if (reason === "cancelled" && cancelRequested) {
            // Cancelado pelo usuário. Banner de retry: o rollback no server já
            // removeu o turno e o texto volta via cancelRetryRef. Botão de
            // parar: o que já foi respondido fica; só a bolha vazia sai.
            if (stopRequested) {
              setMessages((prev) => (
                prev.length > 0 &&
                prev[prev.length - 1].role === "assistant" &&
                !prev[prev.length - 1].content
              ) ? prev.slice(0, -1) : prev);
            }
            continue;
          }
          setError(String(obj.detail ?? "O modelo não respondeu."));
          // A bolha assistente vazia é ruído quando há erro — remove.
          setMessages((prev) => (
            prev.length > 0 &&
            prev[prev.length - 1].role === "assistant" &&
            !prev[prev.length - 1].content
          ) ? prev.slice(0, -1) : prev);
          continue;
        }
        if (kind === "done") {
          setRetrying(null);
          const reply = obj.reply as string | undefined;
          if (!gotContent && reply) {
            setMessages((prev) => [...prev.slice(0, -1), { role: "assistant", content: reply }]);
          }
          if (typeof obj.session_id === "string") { turnSid = obj.session_id; setSid(obj.session_id); }
          break;
        }
        if (kind === "turn_settled") break;
      }
    } catch (e) {
      // Erros de seleção de modelo do proxy (402/403/404/502) ganham mensagem
      // própria no banner de erro do chat; o resto segue o comportamento de
      // antes (banner de quota). O stream não chega a abrir nesses casos.
      const modelErr = explicitModel ? describeSendModelError(e) : null;
      if (modelErr) setError(modelErr);
      else setQuotaHit(String(e));
    } finally {
      setRetrying(null);
      cancelRetryRef.current = null;
      stopTurnRef.current = null;
      setStopping(false);
      setThinking(false);
      setBusy(false);
      // snippet + session_id frescos na sidebar (a sessão pode ter nascido agora)
      const sidNow = turnSid;
      void refreshContext(sidNow);
      let snippet = "";
      if (sidNow) {
        try {
          const detail = await api<{ messages?: { role: string; content: string }[] }>(
            "GET",
            `/api/sessions/${sidNow}`,
          );
          const msgs = detail.messages ?? [];
          const last = msgs[msgs.length - 1];
          if (last) {
            // Carimbo de turno parcial não deve virar snippet — mostra o
            // texto útil depois dele, ou o rótulo amigável.
            const raw = String(last.content);
            const stamped = partialStamp(raw);
            snippet = (stamped ? stamped.rest || stamped.label : raw)
              .replace(/\s+/g, " ")
              .slice(0, 90);
          }
        } catch { /* ignora */ }
      }
      const arr = await loadBots();
      if (selected) {
        setBots((prev) =>
          (arr ?? prev).map((b) =>
            b.id === selected.id
              ? { ...b, session_id: sidNow ?? b.session_id, lastMessage: snippet || b.lastMessage }
              : b,
          ),
        );
      }
    }
  }

  async function undoLastTurn() {
    if (!sid) return;
    setError("");
    try {
      await api("DELETE", `/api/sessions/${sid}/messages/last`);
      await loadThread(selected?.id ?? "");
    } catch (e) {
      setError(String(e));
    }
  }

  // Reenvio após resposta vazia: remove a troca falhada (assistant + user do
  // fim) e reenvia o texto do usuário. O rascunho no composer é preservado.
  async function resendFailed() {
    if (!sid || busy) return;
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    const text = lastUser?.content.trim();
    if (!text) return;
    setError("");
    try {
      await api("DELETE", `/api/sessions/${sid}/messages/last`);
      // espelha a remoção localmente — o append otimista do send() não duplica
      setMessages((prev) => {
        const copy = [...prev];
        while (copy.length && copy[copy.length - 1].role !== "user") copy.pop();
        if (copy.length) copy.pop();
        return copy;
      });
      await send(text);
    } catch (e) {
      setError(String(e));
    }
  }

  // Rollback de contexto: trunca o histórico para ANTES da mensagem enviada
  // (PATCH /truncate, before_seq = quantas mensagens manter) e devolve o
  // texto ao composer — a conversa volta exatamente para aquele momento.
  async function rewindTo(seq: number | undefined, content: string) {
    if (!sid || busy || seq === undefined) return;
    setError("");
    try {
      await api("PATCH", `/api/sessions/${sid}/truncate`, { before_seq: seq });
      setInput(content);
      await loadThread(selected?.id ?? "");
      setNotice("Contexto retrocedido — o que veio depois foi removido; sua mensagem voltou no composer.");
      setTimeout(() => setNotice(""), 4500);
    } catch (e) {
      setError(String(e));
    }
  }

  async function forwardTo(botId: string, content: string) {
    const t = bots.find((b) => b.id === botId);
    if (!t || !fwdMsg) return;
    setFwdMsg(null);
    try {
      let tSid = t.session_id || "";
      if (!tSid) {
        const d = await api<{ session_id?: string }>("GET", `/api/bots/${t.id}/thread`);
        tSid = d.session_id ?? "";
      }
      void (async () => {
        try {
          for await (const _ of sseStream("POST", "/api/chat/stream", {
            message: content,
            surface: "web",
            project_id: t.id,
            ...(tSid ? { session_id: tSid } : {}),
          })) {
            /* drena o turno em background */
          }
          setNotice(`Encaminhado para ${t.name}`);
          setTimeout(() => setNotice(""), 3500);
          void loadBots();
        } catch {
          setError(`Falha ao encaminhar para ${t.name}`);
        }
      })();
    } catch (e) {
      setError(String(e));
    }
  }

  /** Limpar contexto: arquiva a conversa com resumo e começa um contexto
   * novo no mesmo bot. Só roda depois da confirmação (diálogo). */
  async function clearContext() {
    if (!sid) return;
    setError("");
    setClearing(true);
    try {
      const r = await api<{ session_id: string; archived?: string; rotated?: boolean; summarized?: boolean }>(
        "POST",
        `/api/sessions/${sid}/clear-context`,
      );
      setConfirmClear(false);
      if (r.rotated === false) {
        setNotice("Nada para limpar ainda — converse primeiro.");
        setTimeout(() => setNotice(""), 3500);
        return;
      }
      setSid(r.session_id);
      setMessages([]);
      setCtx(null);
      setCompactedAt(null);
      setMarks([
        {
          at: 0,
          kind: "cleared",
          text: r.summarized === false
            ? "Contexto novo · a conversa anterior foi arquivada (sem resumo; o assistente ainda pode buscá-la)"
            : "Contexto novo · a conversa anterior foi arquivada com um resumo que o assistente já conhece",
          archivedSid: r.archived || undefined,
        },
      ]);
      setBots((prev) => prev.map((b) => (b.id === selectedId ? { ...b, session_id: r.session_id, lastMessage: "" } : b)));
    } catch (e) {
      setConfirmClear(false);
      if (e instanceof ApiError && e.status === 409) {
        setError("Há uma resposta em andamento — espere terminar para limpar o contexto.");
      } else {
        setError(String(e));
      }
    } finally {
      setClearing(false);
    }
  }

  async function saveBot() {
    if (!editing) return;
    setError("");
    try {
      if (editing.id === "main") {
        // coordinator: persona vive no config do motor (patch parcial)
        await api("PATCH", "/api/config", {
          coordinator: { persona: form.persona, name: form.name },
        });
      } else {
        await api("PATCH", `/api/bots/${editing.id}`, {
          name: form.name,
          persona: form.persona,
          icon: form.icon,
          color: form.color,
        });
      }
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
      const merged: BotItem = {
        ...created,
        lastMessage: created.last_message ?? created.lastMessage ?? "",
      };
      if (!arr.some((b) => b.id === merged.id)) arr.push(merged);
      setBots([...arr]);
      setSelectedId(merged.id);
    } catch (e) {
      setError(String(e));
    }
  }

  // busca textual nos CONTEXTOS: FTS das sessões filtra bots com conteúdo
  // correspondente ao termo (session_id do resultado → bot dono do thread)
  useEffect(() => {
    const term = search.trim();
    if (!term) { setContextMatches({}); return; }
    const t = setTimeout(async () => {
      try {
        const data = await api<{ results: { session_id: string; snippet?: string }[] }>(
          "GET",
          `/api/sessions/search?q=${encodeURIComponent(term)}&limit=50`,
        );
        const matches: Record<string, string> = {};
        for (const r of data.results ?? []) {
          if (r.session_id && !(r.session_id in matches)) matches[r.session_id] = r.snippet ?? "";
        }
        setContextMatches(matches);
      } catch {
        setContextMatches({});
      }
    }, 250);
    return () => clearTimeout(t);
  }, [search]);

  const term = search.trim().toLowerCase();
  const filtered = bots.filter((b) => {
    if (!term) return true;
    return (
      b.name.toLowerCase().includes(term) ||
      b.persona.toLowerCase().includes(term) ||
      b.session_id in contextMatches
    );
  });

  const iconBtnFor = (bot: BotItem, size = 18) => (
    <IconByName name={bot.icon || "Sparkles"} size={size} color={bot.color || "#6d4acb"} />
  );

  return (
    <VaultLinkProvider value={{ sessionId: sid, onOpenInVault }}>
    <div className="chat-wrap">
      <div className="chat-main">
        {satellite?.eligible && !satellite.connected && !satDismissed && (
          <div className="banner" style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <span style={{ flex: 1 }}>
              <strong>Conectar meu computador</strong> — habilite o satélite para o
              agente usar terminal e navegador da SUA máquina. Sem isso, essas
              habilidades ficam marcadas como indisponíveis.
            </span>
            {satPair ? (
              <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <a href={satPair.deep_link} style={{ fontSize: 12 }}>Abrir Nexus Satellite</a>
                <button
                  className="icon-btn"
                  title="copiar token"
                  onClick={() => void navigator.clipboard.writeText(satPair.token)}
                >
                  ⧉
                </button>
                <span className="muted" style={{ fontSize: 11 }}>aguardando conexão…</span>
              </span>
            ) : (
              <Button variant="primary" size="compact" onClick={() => void pairSatellite()}>
                Conectar satélite
              </Button>
            )}
            <button className="icon-btn" title="dispensar" onClick={() => setSatDismissed(true)}>
              ×
            </button>
          </div>
        )}
        {quotaHit && <div className="banner">{quotaHit}</div>}
        {retrying && (
          <div className="banner">
            {retrying}
            <button className="banner-btn" onClick={() => void cancelRetryRef.current?.()}>
              Cancelar
            </button>
          </div>
        )}
        {error && <div className="banner">{error}</div>}
        {notice && <div className="notice-chip">{notice}</div>}
        {selected && (
          <div className="bot-header">
            <div className="bot-switch">
              <button
                className="bot-switch-btn"
                onClick={() => setBotMenuOpen((v) => !v)}
                aria-haspopup="listbox"
                aria-expanded={botMenuOpen}
                title="Trocar de bot"
              >
                <span className={`bot-avatar ${busy || thinking ? "working" : ""}`} style={{ color: selected.color || "var(--accent)" }}>
                  {iconBtnFor(selected, 16)}
                </span>
                <span className="bot-switch-name">{selected.name}</span>
                {bots.some((b) => b.working && b.id !== selected.id) && <span className="bot-switch-dot" title="outro bot trabalhando" />}
                <ChevronDown size={15} />
              </button>
              {botMenuOpen && (
                <>
                  <div className="bot-switch-scrim" onMouseDown={() => setBotMenuOpen(false)} />
                  <div className="bot-switch-pop">
                    <Input
                      autoFocus
                      placeholder="buscar bot ou conversa…"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      onKeyDown={(e) => e.key === "Escape" && setBotMenuOpen(false)}
                    />
                    <div className="bot-list">
                      {filtered.map((b) => (
                        <div
                          key={b.id}
                          className={`bot-item ${b.id === selectedId ? "active" : ""}`}
                          onClick={() => { setSelectedId(b.id); setBotMenuOpen(false); }}
                        >
                          <span className={`bot-avatar ${b.working || (b.id === selectedId && (busy || thinking)) ? "working" : ""}`} style={{ color: b.color || "var(--accent)" }}>
                            {iconBtnFor(b, 16)}
                          </span>
                          <span className="bot-item-meta">
                            <span className="bot-item-name">{b.name}</span>
                            <span className="bot-item-last">
                              {term && contextMatches[b.session_id]
                                ? `no contexto: ${contextMatches[b.session_id]}`
                                : b.lastMessage || "novo bot"}
                            </span>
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
                    <button
                      className="bot-switch-new"
                      onClick={() => {
                        setBotMenuOpen(false);
                        setForm({ name: "", persona: "", icon: "Bot", color: COLOR_SET[1] });
                        setPersonaView("edit");
                        setCreating(true);
                      }}
                    >
                      <Plus size={15} /> Novo bot
                    </button>
                  </div>
                </>
              )}
            </div>
            <span className="bot-header-actions">
              <button
                className="icon-btn"
                title="Editar bot"
                aria-label="Editar bot"
                onClick={() => {
                  setForm({ name: selected.name, persona: selected.persona, icon: selected.icon || "Sparkles", color: selected.color || COLOR_SET[0] });
                  setPersonaView(selected.persona.trim() ? "preview" : "edit");
                  setEditing({ ...selected });
                }}
              >
                <Pencil size={15} />
              </button>
              <button
                className="icon-btn"
                title={busy ? "Espere a resposta terminar para limpar o contexto" : "Limpar contexto — arquiva esta conversa com um resumo e começa do zero"}
                aria-label="Limpar contexto"
                onClick={() => setConfirmClear(true)}
                disabled={!sid || busy || messages.length === 0}
              >
                <Eraser size={16} />
              </button>
            </span>
          </div>
        )}
        <div
          className={`messages ${dragOver ? "drag-over" : ""}`}
          ref={scroller}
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
            addFiles(Array.from(e.dataTransfer.files));
          }}
        >
          {dragOver && <div className="drop-hint">Solte para anexar</div>}
          {messages.length === 0 && marks.length === 0 && selected && (
            <div className="chat-empty">
              <span className="chat-empty-mark" style={{ color: selected.color || "var(--accent)" }}>
                {iconBtnFor(selected, 22)}
              </span>
              <h2>{selected.name}</h2>
              <p>
                O que vamos fazer hoje? Pode escrever, colar uma imagem ou arrastar
                um arquivo. O que importar fica guardado no seu vault.
              </p>
            </div>
          )}
          {messages.map((m, i) => {
            const isLast = i === messages.length - 1;
            const before = marks.filter((mk) => mk.at === i);
            const dividers = before.map((mk, k) => <ThreadDivider key={`mk-${i}-${k}`} mark={mk} />);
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
                      onClick={() => void rewindTo(m.seq, m.content)}
                    >
                      <RotateCcw size={13} /> Retroceder
                    </button>
                  )}
                </div>
              );
            }
            // Carimbo de turno parcial: aviso, não fala do assistente.
            const stamp = partialStamp(m.content);
            if (stamp) {
              const rest = stamp.rest;
              return (
                <div key={i} className="msg assistant">
                  {dividers}
                  <div className="partial-note">
                    {stamp.label}
                    {!busy && m.content.startsWith(EMPTY_RESPONSE_STAMP) && (
                      <>{" "}<button className="linkish" onClick={() => void resendFailed()}>Reenvie a mensagem</button></>
                    )}
                  </div>
                  {rest && (
                    <AssistantMsg
                      content={rest}
                      sid={sid ?? undefined}
                      seq={m.seq}
                      pinned={m.pinned}
                      feedback={m.feedback}
                      onUndo={isLast && !busy ? undoLastTurn : undefined}
                      onForward={() => setFwdMsg({ content: rest })}
                    />
                  )}
                </div>
              );
            }
            if (m.content) {
              return (
                <div key={i} className="msg-group">
                  {dividers}
                <AssistantMsg
                  content={m.content}
                  sid={sid ?? undefined}
                  seq={m.seq}
                  pinned={m.pinned}
                  feedback={m.feedback}
                  onUndo={isLast && !busy ? undoLastTurn : undefined}
                  onForward={() => setFwdMsg({ content: m.content })}
                />
                </div>
              );
            }
            return isLast && (thinking || busy) ? (
              <div key={i} className="msg assistant">
                {dividers}
                <span className="thinking" aria-label="pensando">
                  <span /><span /><span />
                </span>
              </div>
            ) : dividers.length ? <div key={i}>{dividers}</div> : null;
          })}
          {marks.filter((mk) => mk.at >= messages.length).map((mk, k) => (
            <ThreadDivider key={`tail-${k}`} mark={mk} />
          ))}
        </div>
        <div className="composer">
          {pending.length > 0 && (
            <div className="composer-attachments">
              {pending.map((a) => (
                <span key={a.id} className={`att-chip ${a.error ? "error" : a.path ? "ready" : "uploading"}`}>
                  {a.preview ? <img src={a.preview} alt="" /> : <FileText size={14} />}
                  <span className="att-name" title={a.name}>{a.name}</span>
                  <span className="att-meta">{a.error ?? (a.path ? humanSize(a.size) : `${Math.round(a.progress * 100)}%`)}</span>
                  {!a.path && !a.error && (
                    <span className="att-progress" style={{ width: `${Math.round(a.progress * 100)}%` }} />
                  )}
                  <button className="att-remove" aria-label={`remover ${a.name}`} onClick={() => removePending(a.id)}>
                    <X size={12} />
                  </button>
                </span>
              ))}
            </div>
          )}
          <div className="composer-box">
            <button
              className="composer-icon"
              title="Anexar arquivo ou imagem (ou cole / arraste aqui)"
              aria-label="Anexar arquivo"
              onClick={() => fileInputRef.current?.click()}
              disabled={!selected}
            >
              <Paperclip size={17} />
            </button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                addFiles(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <textarea
              ref={composerRef}
              placeholder={selected ? `Escreva para ${selected.name}…` : "Pergunte qualquer coisa…"}
              value={input}
              rows={1}
              onChange={(e) => { setInput(e.target.value); grow(); }}
              onPaste={(e) => {
                const files = Array.from(e.clipboardData.files ?? []);
                if (files.length) {
                  e.preventDefault();
                  addFiles(files);
                }
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send();
                }
              }}
            />
            <div className="composer-tools">
              <ContextRing snap={ctx} compactedAt={compactedAt} />
              <ModelPicker value={chatModel} onChange={changeChatModel} />
              {busy ? (
                <button
                  className="composer-send composer-stop"
                  onClick={() => void stopTurnRef.current?.()}
                  disabled={stopping || !sid}
                  aria-label="Parar"
                  title={stopping ? "Parando…" : "Parar a resposta"}
                >
                  <Square size={13} fill="currentColor" />
                </button>
              ) : (
                <button
                  className="composer-send"
                  onClick={() => void send()}
                  disabled={
                    pending.some((p) => !p.path && !p.error) ||
                    (!input.trim() && !pending.some((p) => p.path && !p.error))
                  }
                  aria-label="Enviar"
                  title="Enviar (Enter) · Shift+Enter quebra linha"
                >
                  <ArrowUp size={17} />
                </button>
              )}
            </div>
          </div>
          <p className="composer-hint">Enter envia · Shift+Enter quebra linha · cole ou arraste arquivos</p>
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
            {menuBot.bot.id !== "main" && (
              <button
                className="menu-item danger"
                onClick={() => {
                  setDeleting(menuBot.bot);
                  setMenuBot(null);
                }}
              >
                Apagar
              </button>
            )}
          </div>
        </>
      )}

      {/* ---- dialog: criar/editar bot ---- */}
      <Dialog
        wide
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
          <div>
            <span className="t-label-caps">Instruções (persona) — cole markdown e veja formatado</span>
            <div className="persona-editor">
              <div className="tabs" style={{ padding: "var(--space-1) var(--space-2) 0" }}>
                <button
                  className={`tab ${personaView === "edit" ? "active" : ""}`}
                  onClick={() => setPersonaView("edit")}
                >
                  Markdown
                </button>
                <button
                  className={`tab ${personaView === "preview" ? "active" : ""}`}
                  onClick={() => setPersonaView("preview")}
                >
                  Formatado
                </button>
              </div>
              {personaView === "edit" ? (
                <Textarea
                  rows={7}
                  value={form.persona}
                  onChange={(e) => setForm({ ...form, persona: e.target.value })}
                  onPaste={() => setTimeout(() => setPersonaView("preview"), 20)}
                  placeholder="ex.: ## Papel&#10;- cuidadoso com fontes&#10;- responde em pt-BR"
                  className="persona-edit-area"
                />
              ) : (
                <div className="persona-preview md">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{form.persona}</ReactMarkdown>
                </div>
              )}
            </div>
          </div>
          <div>
            <span className="t-label-caps">Avatar (ícone)</span>
            <div className="icon-picker">
              {ICON_SET.map((n) => (
                <button
                  key={n}
                  className={`icon-pick ${form.icon === n ? "active" : ""}`}
                  onClick={() => setForm({ ...form, icon: n })}
                  title={n}
                >
                  <IconByName name={n} size={18} />
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="t-label-caps">Cor — forte</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_STRONG.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
            <span className="t-label-caps" style={{ display: "block", marginTop: 10 }}>Cor — suave</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_SOFT.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
          </div>
        </div>
      </Dialog>


      <Dialog
        open={fwdMsg !== null}
        title="Encaminhar para outro bot"
        onClose={() => setFwdMsg(null)}
      >
        <div className="fwd-list">
          {bots
            .filter((b) => b.id !== selectedId)
            .map((b) => (
              <button
                key={b.id}
                className="fwd-item"
                onClick={() => void forwardTo(b.id, fwdMsg?.content ?? "")}
              >
                <span
                  className="fwd-avatar"
                  style={{ background: `${b.color || "#6d4acb"}1f`, color: b.color || "#6d4acb" }}
                >
                  {b.name.slice(0, 1).toUpperCase()}
                </span>
                <span>
                  <strong>{b.name}</strong>
                  <small>@{b.handle}</small>
                </span>
              </button>
            ))}
        </div>
      </Dialog>
      <ConfirmDialog
        open={confirmClear}
        title="Limpar o contexto?"
        message="A conversa vai para o arquivo e um contexto novo começa neste bot. O assistente guarda um resumo e ainda consegue buscar os detalhes da conversa arquivada quando precisar."
        confirmLabel={clearing ? "Arquivando…" : "Limpar contexto"}
        onConfirm={() => void clearContext()}
        onClose={() => setConfirmClear(false)}
      />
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
    </VaultLinkProvider>
  );
}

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
