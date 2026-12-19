// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useLayoutEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { Paperclip, ArrowUp, Square, X, FileText } from "lucide-react";
import { ContextRing, type ContextSnapshot } from "./ContextRing";
import { ModelPicker } from "../ModelPicker";
import { ReasoningPicker } from "./ReasoningPicker";
import type { ReasoningChoice } from "../../apiRouting";
import { MicButton } from "./voice/MicButton";
import { QueueChips } from "./QueueChips";
import { nextMode, type ChatMode, type RoleDefaults } from "./modes";
import { usePicker } from "./usePicker";
import { humanSize, type MsgAttachment, type QueuedItem } from "./chatUtils";
import type { Attachments } from "./useAttachments";
import type { BotItem } from "./bots";
import { useT } from "../../i18n";

type Props = {
  bot: BotItem | null;
  bots: BotItem[];
  input: string;
  setInput: Dispatch<SetStateAction<string>>;
  att: Attachments;
  busy: boolean;
  stopping: boolean;
  sid: string | null;
  ctx: ContextSnapshot | null;
  compactedAt: Date | null;
  chatModel: string;
  onModel: (m: string) => void;
  /** Execution-mode model + setter: in plan mode the picker becomes a Plan × Execution matrix. */
  executeModel: string;
  onExecuteModel: (m: string) => void;
  onModelDefaults: (d: RoleDefaults) => void;
  mode: ChatMode;
  onMode: (m: ChatMode) => void;
  reasoning: ReasoningChoice;
  onReasoning: (r: ReasoningChoice) => void;
  queued: QueuedItem[];
  runningMode?: string;
  onRemoveQueued: (qid: string) => void;
  onSend: (text: string, attachments: MsgAttachment[]) => void;
  onStop: () => void;
};

/** Composer box: attachments, @mentions, "/" commands, queue and send/stop. */
export function Composer(p: Props) {
  const { t } = useT();
  const { bot, input, att, busy } = p;
  const ref = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [caret, setCaret] = useState(0);
  const picker = usePicker(input, caret, p.bots);

  // grows with the content (including when the text returns via rewind/cancel)
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    if (input) el.style.height = Math.min(320, el.scrollHeight) + "px";
  }, [input]);

  const canSend = !att.uploading && (input.trim() !== "" || att.ready.length > 0);

  function submit() {
    if (!bot || !canSend) return;
    p.onSend(input.trim(), att.ready);
    p.setInput("");
    att.clear();
  }

  function pick(i: number) {
    const r = picker.choose(picker.items[i]);
    if (!r) return;
    p.setInput(r.text);
    requestAnimationFrame(() => {
      ref.current?.focus();
      ref.current?.setSelectionRange(r.caret, r.caret);
      setCaret(r.caret);
    });
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (picker.open) {
      if (e.key === "ArrowDown") { e.preventDefault(); picker.move(1); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); picker.move(-1); return; }
      if (e.key === "Escape") { e.preventDefault(); picker.close(); return; }
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
        e.preventDefault();
        pick(picker.active);
        return;
      }
    }
    if (e.key === "Tab" && e.shiftKey) {
      e.preventDefault();
      p.onMode(nextMode(p.mode));
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <div className={`composer${p.mode === "plan" ? " composer--plan" : ""}`}>
      <QueueChips items={p.queued} runningMode={p.runningMode} onRemove={p.onRemoveQueued} />
      {att.pending.length > 0 && (
        <div className="composer-attachments">
          {att.pending.map((a) => (
            <span key={a.id} className={`att-chip ${a.error ? "error" : a.path ? "ready" : "uploading"}`}>
              {a.preview ? <img src={a.preview} alt="" /> : <FileText size={14} />}
              <span className="att-name" title={a.name}>{a.name}</span>
              <span className="att-meta">{a.error ?? (a.path ? humanSize(a.size) : `${Math.round(a.progress * 100)}%`)}</span>
              {!a.path && !a.error && (
                <span className="att-progress" style={{ width: `${Math.round(a.progress * 100)}%` }} />
              )}
              <button className="att-remove" aria-label={t("chat.composer.removeAtt", { name: a.name })} onClick={() => att.remove(a.id)}>
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}
      <div className="composer-tools">
        <ContextRing snap={p.ctx} compactedAt={p.compactedAt} />
        <ModelPicker
          value={p.chatModel}
          onChange={p.onModel}
          onDefaults={p.onModelDefaults}
          matrix={
            p.mode === "plan"
              ? { plan: p.chatModel, execute: p.executeModel, onPlan: p.onModel, onExecute: p.onExecuteModel }
              : undefined
          }
        />
        <ReasoningPicker value={p.reasoning} onChange={p.onReasoning} model={p.chatModel} />
        <button
          type="button"
          className={`plan-toggle${p.mode === "plan" ? " on" : ""}`}
          aria-pressed={p.mode === "plan"}
          title={t(p.mode === "plan" ? "chat.mode.tipOn" : "chat.mode.tipOff")}
          onClick={() => p.onMode(nextMode(p.mode))}
        >
          {t("chat.mode.plan")}
        </button>
      </div>
      <div className="composer-box">
        {picker.open && (
          <ul className="picker" role="listbox">
            {picker.items.map((it, i) => (
              <li
                key={it.key}
                role="option"
                aria-selected={i === picker.active}
                className={`picker-item ${i === picker.active ? "active" : ""}`}
                onMouseDown={(e) => { e.preventDefault(); pick(i); }}
                onMouseEnter={() => picker.setActive(i)}
              >
                <span className="picker-label" style={it.color ? { color: it.color } : undefined}>{it.label}</span>
                {it.hint && <span className="picker-hint">{it.hint}</span>}
              </li>
            ))}
          </ul>
        )}
        <button
          className="composer-icon"
          title={t("chat.composer.attachTitle")}
          aria-label={t("chat.composer.attach")}
          onClick={() => fileRef.current?.click()}
          disabled={!bot}
        >
          <Paperclip size={17} />
        </button>
        <input
          ref={fileRef}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            att.add(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        <textarea
          ref={ref}
          placeholder={bot ? t("chat.composer.writeTo", { name: bot.name }) : t("chat.composer.askAnything")}
          value={input}
          rows={3}
          onChange={(e) => { p.setInput(e.target.value); setCaret(e.target.selectionStart); }}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData.files ?? []);
            if (files.length) {
              e.preventDefault();
              att.add(files);
            }
          }}
          onKeyDown={onKeyDown}
        />
        <div className="composer-actions">
          <MicButton
            disabled={!bot}
            onText={(txt) => p.setInput((cur) => (cur.trim() ? `${cur.trimEnd()} ${txt}` : txt))}
          />
          {busy && (
            <button
              className="composer-send composer-stop"
              onClick={p.onStop}
              disabled={p.stopping || !p.sid}
              aria-label={t("chat.composer.stop")}
              title={p.stopping ? t("chat.composer.stopping") : t("chat.composer.stopTitle")}
            >
              <Square size={13} fill="currentColor" />
            </button>
          )}
          {(!busy || canSend) && (
            <button
              className="composer-send"
              onClick={submit}
              disabled={!canSend}
              aria-label={busy ? t("chat.composer.queue") : t("chat.composer.send")}
              title={busy ? t("chat.composer.queueTitle") : t("chat.composer.sendTitle")}
            >
              <ArrowUp size={17} />
            </button>
          )}
        </div>
      </div>
      <p className="composer-hint">
        {busy
          ? t("chat.composer.hintBusy")
          : t("chat.composer.hint")}
      </p>
    </div>
  );
}
