// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useT } from "../../i18n";
import { hintText, thinkingWords, type RoutingHint } from "./liveWords";
import { useRotatingWord } from "./useRotatingWord";
import { useRef, useState } from "react";
import { copyRich } from "../../clipboard";
import {
  Copy, Check, RotateCcw, Pin, ThumbsUp, ThumbsDown, Volume2, Square, Forward, FileCode2, Brain,
} from "lucide-react";
import { api, getToken } from "../../api";
import { VaultPreview, VaultSessionScope } from "./VaultLink";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { LatestPlanCard, ToolTimeline } from "./ToolTimeline";
import { BotDialogPanel } from "./BotDialogPanel";
import { CONSULT_TOOL } from "./consult";
import type { PlanResult } from "./planModel";
import type { BotRef, ToolStep } from "./chatUtils";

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

export function AssistantMsg({
  content,
  sid,
  seq,
  pinned,
  feedback,
  onUndo,
  onForward,
  bot,
  tools,
  planResult,
  reasoning,
  reasoningLive,
  hint,
}: {
  content: string;
  sid?: string;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  onUndo?: () => void;
  onForward?: () => void;
  bot?: BotRef | null;
  tools?: ToolStep[];
  /** Plan attached to the `done` event (turn without `plan` tool steps). */
  planResult?: PlanResult;
  reasoning?: string;
  /** Reasoning still in progress: the label varies while the model thinks. */
  reasoningLive?: boolean;
  hint?: RoutingHint | null;
}) {
  const { t } = useT();
  const [copied, setCopied] = useState(false);
  const [isPinned, setIsPinned] = useState(Boolean(pinned));
  const [fb, setFb] = useState<"up" | "down" | null>(feedback ?? null);
  const [speaking, setSpeaking] = useState(false);
  const [raw, setRaw] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [previewPath, setPreviewPath] = useState<string | null>(null);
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
      {bot && <span className="bot-chip">@{bot.handle} · {bot.name}</span>}
      <ThinkingRow text={reasoning} live={reasoningLive} hint={hint} />
      {tools && tools.some((s) => s.name === CONSULT_TOOL) && <BotDialogPanel steps={tools} owner={bot} />}
      {tools && tools.some((s) => s.name !== CONSULT_TOOL) && (
        <ToolTimeline steps={tools.filter((s) => s.name !== CONSULT_TOOL)} planCard={false} />
      )}
      <div ref={bodyRef} className={`msg assistant ${raw ? "raw" : "md"}`}>
        {raw ? (
          <pre className="msg-raw">{content}</pre>
        ) : (
          <VaultSessionScope sessionId={sid}>
            <RichMarkdown text={content} onVaultLink={setPreviewPath} />
            {previewPath && <VaultPreview path={previewPath} onClose={() => setPreviewPath(null)} />}
          </VaultSessionScope>
        )}
      </div>
      {(tools || planResult) && <LatestPlanCard steps={tools ?? []} fallback={planResult} />}
      <div className="msg-actions">
        <button
          className={`icon-btn${isPinned ? " is-active" : ""}`}
          title={isPinned ? t("chat.msg.unpin") : t("chat.msg.pin")}
          onClick={() => void setPin()}
        >
          <Pin size={14} />
        </button>
        <button
          className={`icon-btn${fb === "up" ? " is-active" : ""}`}
          title={fb === "up" ? t("chat.msg.removeUp") : t("chat.msg.useful")}
          onClick={() => void sendFb("up")}
        >
          <ThumbsUp size={14} />
        </button>
        <button
          className={`icon-btn${fb === "down" ? " is-active" : ""}`}
          title={fb === "down" ? t("chat.msg.removeDown") : t("chat.msg.notUseful")}
          onClick={() => void sendFb("down")}
        >
          <ThumbsDown size={14} />
        </button>
        <button
          className={`icon-btn${speaking ? " is-active" : ""}`}
          title={speaking ? t("chat.msg.stopReading") : t("chat.msg.readAloud")}
          onClick={() => void toggleSpeak()}
        >
          {speaking ? <Square size={14} /> : <Volume2 size={14} />}
        </button>
        {onForward && (
          <button className="icon-btn" title={t("chat.msg.forward")} onClick={onForward}>
            <Forward size={14} />
          </button>
        )}
        <button
          className="icon-btn"
          title={raw ? t("chat.msg.viewFormatted") : t("chat.msg.viewMarkdown")}
          onClick={() => setRaw(!raw)}
        >
          <FileCode2 size={14} />
        </button>
        <button
          className="icon-btn"
          title={t("chat.msg.copy")}
          onClick={() => {
            void copyRich(content, raw ? undefined : bodyRef.current?.innerHTML);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
        </button>
        {onUndo && (
          <button className="icon-btn" title={t("chat.msg.undo")} onClick={onUndo}>
            <RotateCcw size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

/** Reasoning line: on the left the words that vary while the model works
 * (or "Reasoning ▸", which opens the text); on the right, how the request was read
 * ("Got it: code — an elaborate job"), from the start of the turn. */
export function ThinkingRow({ text, live, hint }: { text?: string; live?: boolean; hint?: RoutingHint | null }) {
  const [open, setOpen] = useState(false);
  const { t } = useT();
  const word = useRotatingWord(thinkingWords(), !!live, 2400);
  const h = hintText(hint);
  if (!text && !live && !h) return null;
  const label = live ? <span className="reasoning-word" key={word}>{word}…</span> : t("chat.reasoning");
  return (
    <div className="reasoning">
      <div className="thinking-row">
        {text ? (
          <button className="reasoning-head" onClick={() => setOpen(!open)} aria-expanded={open}>
            <Brain size={13} />{" "}{label} {open ? "▾" : "▸"}
          </button>
        ) : live ? (
          <span className="reasoning-head reasoning-idle"><Brain size={13} />{" "}{label}</span>
        ) : <span />}
        {h && <span className="thinking-hint">{h}</span>}
      </div>
      {open && text && <p className="reasoning-text">{text}</p>}
    </div>
  );
}
