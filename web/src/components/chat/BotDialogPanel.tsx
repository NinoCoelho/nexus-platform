// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { ChevronRight, Loader2, MessagesSquare, Wrench } from "lucide-react";
import { api } from "../../api";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
import type { BotRef, ToolStep } from "./chatUtils";
import { IconByName, type BotItem } from "./bots";
import { consultEntries, type ConsultEntry } from "./consult";
import { RichMarkdown } from "../markdown/RichMarkdown";

type Row = { role: string; content: string };

// Lista de bots compartilhada entre painéis (uma busca por carga da página).
let botsCache: Promise<BotItem[]> | null = null;
function useBotList(): BotItem[] {
  const [bots, setBots] = useState<BotItem[]>([]);
  useEffect(() => {
    let alive = true;
    botsCache ??= api<BotItem[]>("GET", "/api/bots")
      .then((l) => (Array.isArray(l) ? l : []))
      .catch(() => {
        botsCache = null;
        return [];
      });
    botsCache.then((l) => alive && setBots(l));
    return () => {
      alive = false;
    };
  }, []);
  return bots;
}

const norm = (h?: string) => (h ?? "").replace(/^@/, "").toLowerCase();

/** Avatar do bot (ícone + cor configurados), no mesmo estilo do seletor de bots. */
function BotAvatar({ bot }: { bot?: Pick<BotItem, "icon" | "color"> }) {
  const color = bot?.color || "var(--accent)";
  return (
    <span className="bot-avatar consult-avatar" style={{ color }} aria-hidden>
      <IconByName name={bot?.icon || "Sparkles"} size={14} color={bot?.color || undefined} />
    </span>
  );
}

/** Transcrição completa da sessão filha (o bot consultado, com o que ele fez). */
function TranscriptDialog({ entry, onClose }: { entry: ConsultEntry; onClose: () => void }) {
  const { t } = useT();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!entry.childSessionId) return;
    let alive = true;
    api<{ messages?: Row[] }>("GET", `/api/sessions/${encodeURIComponent(entry.childSessionId)}`)
      .then((d) => {
        if (alive) setRows((d.messages ?? []).filter((m) => m.role === "user" || m.role === "assistant"));
      })
      .catch((e: unknown) => alive && setError(String((e as Error)?.message ?? e)));
    return () => {
      alive = false;
    };
  }, [entry.childSessionId]);
  return (
    <Dialog open title={t("chat.consult.transcriptTitle", { handle: entry.handle })} onClose={onClose} wide>
      {error && <p className="consult-error">{error}</p>}
      {!rows && !error && <p className="muted">{t("chat.consult.loading")}</p>}
      <div className="consult-transcript">
        {rows?.filter((r) => r.content?.trim()).map((r, i) => (
          <div key={i} className={`consult-bubble ${r.role === "user" ? "owner" : "bot"}`}>
            <RichMarkdown text={r.content} />
          </div>
        ))}
      </div>
    </Dialog>
  );
}

/** Diálogo entre o dono do chat e os bots que ele consultou neste turno. */
export function BotDialogPanel({ steps, owner }: { steps: ToolStep[]; owner?: BotRef | null }) {
  const { t } = useT();
  const bots = useBotList();
  const ownerBot = owner ? bots.find((b) => (owner.id && b.id === owner.id) || norm(b.handle) === norm(owner.handle)) : undefined;
  const entries = consultEntries(steps);
  const running = entries.some((e) => e.status === "running");
  const [open, setOpen] = useState<boolean | null>(null);
  const [transcript, setTranscript] = useState<ConsultEntry | null>(null);
  if (!entries.length) return null;
  const expanded = open ?? running;
  const who = [...new Set(entries.map((e) => `@${e.handle}`))].join(" · ");

  return (
    <div className={`consult-panel${expanded ? " open" : ""}`}>
      <button className="consult-head" onClick={() => setOpen(!expanded)} aria-expanded={expanded}>
        <ChevronRight size={14} className="consult-chev" />
        <MessagesSquare size={14} />
        <span className="consult-title">{t("chat.consult.title", { who })}</span>
        {running && <Loader2 size={13} className="spin" />}
      </button>
      {expanded && (
        <div className="consult-body">
          {entries.map((e) => (
            <div key={e.id} className="consult-round">
              <div className="consult-row owner">
              <div className="consult-bubble owner">
                <span className="consult-from">→ @{e.handle}</span>
                <RichMarkdown text={e.ask} />
              </div>
              <BotAvatar bot={ownerBot} />
              </div>
              <div className="consult-row bot">
              <BotAvatar bot={bots.find((b) => norm(b.handle) === e.handle)} />
              <div className={`consult-bubble bot${e.status === "error" ? " failed" : ""}`}>
                <span className="consult-from">
                  @{e.handle}{e.name && e.name !== e.handle ? ` · ${e.name}` : ""}
                </span>
                {e.tools.length > 0 && (
                  <div className="consult-tools">
                    {e.tools.map((tool, i) => (
                      <span key={i} className={`consult-tool ${tool.status}`}>
                        <Wrench size={11} /> {tool.name}
                      </span>
                    ))}
                  </div>
                )}
                {e.reply ? (
                  <RichMarkdown text={e.reply} />
                ) : e.status === "running" ? (
                  <span className="muted">{t("chat.consult.waiting")}</span>
                ) : null}
                {e.status === "error" && (
                  <p className="consult-error">{e.error || t("chat.consult.failed")}</p>
                )}
                {e.childSessionId && e.status !== "running" && (
                  <button className="consult-link" onClick={() => setTranscript(e)}>
                    {t("chat.consult.transcript")}
                  </button>
                )}
              </div>
              </div>
            </div>
          ))}
        </div>
      )}
      {transcript && <TranscriptDialog entry={transcript} onClose={() => setTranscript(null)} />}
    </div>
  );
}
