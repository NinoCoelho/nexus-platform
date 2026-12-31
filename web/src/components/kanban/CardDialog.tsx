// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { errorMessage, t, useT } from "../../i18n";
import { RichMarkdown, toggleTaskLine } from "../markdown/RichMarkdown";
import MarkdownEditor from "../markdown/MarkdownEditor";
import { VaultPreview } from "../chat/VaultLink";
import { useNotifications } from "../notifications/NotificationsProvider";
import { AssigneePicker, assigneeLabel, isBotEntry } from "../common/AssigneePicker";
import { kanban, type Card, type Lane, type Priority } from "./api";
import { eventAuthor, eventText, writtenComments } from "./historyModel";
import { useConfirm } from "../../hooks/useConfirm";

export const PRIORITIES: Priority[] = ["low", "med", "high", "urgent"];
export const priorityLabel = (p: Priority): string => t(`kanban.priority.${p}`);
export const statusLabel = (s: "running" | "done" | "failed"): string => t(`kanban.status.${s}`);

const csv = (s: string) => s.split(",").map((x) => x.trim().replace(/^[#@]/, "")).filter(Boolean);
const fmtAt = (iso: string) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(); };

const HISTORY_KEY = "kanban:hideHistory";
const readHidden = () => { try { return localStorage.getItem(HISTORY_KEY) === "1"; } catch { return false; } };

interface Props {
  boardPath: string;
  lanes: Lane[];
  /** Existing card; absent = create. */
  card?: Card;
  /** Card column (or the initial one, on create). */
  laneId: string;
  onClose: () => void;
  /** Algo mudou no servidor: recarregar o board. */
  onChanged: () => void | Promise<void>;
  /** Omitted where deleting is not offered (e.g. the Collaboration overview). */
  onDelete?: (card: Card) => void;
  onActivity?: (card: Card) => void;
}

export function CardDialog({ boardPath, lanes, card, laneId, onClose, onChanged, onDelete, onActivity }: Props) {
  const { t } = useT();
  const { openSession } = useNotifications();
  const create = !card;
  const [edit, setEdit] = useState(create);
  const [title, setTitle] = useState(card?.title ?? "");
  const [body, setBody] = useState(card?.body ?? "");
  const [due, setDue] = useState(card?.due ?? "");
  const [priority, setPriority] = useState<Priority | "">(card?.priority ?? "");
  const [labels, setLabels] = useState((card?.labels ?? []).join(", "));
  const [assignees, setAssignees] = useState<string[]>(card?.assignees ?? []);
  const [comment, setComment] = useState("");
  const [lane, setLane] = useState(laneId);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [hideHistory, setHideHistory] = useState(readHidden);
  const [previewPath, setPreviewPath] = useState<string | null>(null);

  const written = card ? writtenComments(card) : [];
  const hasHistory = (card?.comments?.length ?? 0) > written.length;
  const shown = hideHistory ? written : (card?.comments ?? []);

  function toggleHistory() {
    const next = !hideHistory;
    setHideHistory(next);
    try { localStorage.setItem(HISTORY_KEY, next ? "1" : "0"); } catch { /* preference only */ }
  }

  async function run(fn: () => Promise<unknown>, close = false) {
    setBusy(true);
    setErr("");
    try {
      await fn();
      await onChanged();
      if (close) onClose();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(async () => {
      const meta = { due: due || null, priority, labels: csv(labels), assignees };
      if (!card) {
        await kanban.addCard(boardPath, { lane, title: title.trim(), body, ...meta });
      } else {
        await kanban.patchCard(boardPath, card.id, {
          title: title.trim() || card.title,
          body,
          ...meta,
          ...(lane !== laneId ? { lane } : {}),
        });
      }
    }, true);

  const [confirm, confirmEl] = useConfirm();
  const stopRun = async (c: Card) => {
    if (!(await confirm({ title: t("kanban.card.stop"), message: t("kanban.card.stopConfirm", { name: c.title }), confirmLabel: t("kanban.card.stop") }))) return;
    await run(() => kanban.cancelCard(boardPath, c.id));
  };
  const removeComment = async (cardId: string, commentId: string, author: string) => {
    if (!(await confirm({ title: t("kanban.comments.delete"), message: t("kanban.comments.deleteConfirm", { name: author }), confirmLabel: t("kanban.comments.delete") }))) return;
    await run(() => kanban.deleteComment(boardPath, cardId, commentId));
  };

  const st = card?.status;
  const laneTitle = lanes.find((l) => l.id === laneId)?.title;
  // o idioma decide onde o nome da coluna entra na frase ("em X" / "in X")
  const [inLanePre, inLanePost] = t("kanban.card.inLane", { lane: "\u0001" }).split("\u0001");

  const actions = edit ? (
    <>
      <Button variant="ghost" disabled={busy} onClick={() => (create ? onClose() : setEdit(false))}>{t("kanban.action.cancel")}</Button>
      <Button variant="primary" loading={busy} disabled={create && !title.trim()} onClick={() => void save()}>
        {create ? t("kanban.card.create") : t("kanban.action.save")}
      </Button>
    </>
  ) : (
    <>
      {onDelete ? <Button variant="destructive" disabled={busy} onClick={() => card && onDelete(card)}>{t("kanban.action.delete")}</Button> : null}
      <span className="kbx-spacer" />
      {card?.session_id && onActivity && <Button variant="ghost" onClick={() => onActivity(card)}>{t("kanban.card.activity")}</Button>}
      {card?.session_id && (
        <Button variant="ghost" onClick={() => { onClose(); openSession(card.session_id!); }}>{t("kanban.card.openChat")}</Button>
      )}
      {card && st === "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void stopRun(card)}>{t("kanban.card.stop")}</Button>
      )}
      {card && st === "failed" && card.session_id && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.retryCard(boardPath, card.id, "continue"))}>{t("kanban.retry.continue")}</Button>
      )}
      {card && st !== "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.dispatchCard(boardPath, card.id))}>
          {st ? t("kanban.card.runAgain") : t("kanban.card.runAgent")}
        </Button>
      )}
      {card && (
        <Button variant="secondary" disabled={busy}
          onClick={() => void run(() => (card.completed_at ? kanban.reopenCard(boardPath, card.id) : kanban.completeCard(boardPath, card.id)), true)}>
          {card.completed_at ? t("kanban.card.reopen") : t("kanban.card.complete")}
        </Button>
      )}
      <Button variant="ghost" onClick={onClose}>{t("kanban.action.close")}</Button>
      <Button variant="primary" onClick={() => setEdit(true)}>{t("kanban.action.edit")}</Button>
    </>
  );

  return (
    <Dialog open wide title={create ? t("kanban.card.new") : edit ? t("kanban.card.edit") : (card?.title ?? "")} onClose={onClose} actions={actions} dismissible={!previewPath}>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      {confirmEl}
      {edit ? (
        <form className="kbx-form" onSubmit={(e) => { e.preventDefault(); if (title.trim() || !create) void save(); }}>
          <label className="kbx-field">
            <span>{t("kanban.card.title")}</span>
            <Input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("kanban.card.titlePlaceholder")} />
          </label>
          <div className="kbx-grid">
            <label className="kbx-field">
              <span>{t("kanban.card.lane")}</span>
              <select className="input" value={lane} onChange={(e) => setLane(e.target.value)}>
                {lanes.map((l) => <option key={l.id} value={l.id}>{l.title}</option>)}
              </select>
            </label>
            <label className="kbx-field">
              <span>{t("kanban.card.dueLabel")}</span>
              <input className="input" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            </label>
            <label className="kbx-field">
              <span>{t("kanban.card.priority")}</span>
              <select className="input" value={priority} onChange={(e) => setPriority(e.target.value as Priority | "")}>
                <option value="">{t("kanban.card.noPriority")}</option>
                {PRIORITIES.map((p) => <option key={p} value={p}>{priorityLabel(p)}</option>)}
              </select>
            </label>
            <label className="kbx-field">
              <span>{t("kanban.card.assignees")}</span>
              <AssigneePicker value={assignees} onChange={setAssignees} path={boardPath} label={t("kanban.card.assignees")} />
              {assignees.some(isBotEntry) && <small className="kbx-hint">{t("kanban.assignee.botHint")}</small>}
            </label>
          </div>
          <label className="kbx-field">
            <span>{t("kanban.card.labels")}</span>
            <Input value={labels} onChange={(e) => setLabels(e.target.value)} placeholder={t("kanban.card.labelsPlaceholder")} />
          </label>
          <div className="kbx-field">
            <span>{t("kanban.card.description")}</span>
            <MarkdownEditor label={t("kanban.card.description")} value={body} onChange={setBody} />
          </div>
        </form>
      ) : card && (
        <div className="kbx-view">
          <p className="kbx-sub">{inLanePre}<strong>{laneTitle}</strong>{inLanePost}{st && <span className={`kbx-status ${st}`}>{statusLabel(st)}</span>}</p>
          {(card.priority || card.due || card.labels?.length || card.assignees?.length) && (
            <div className="kbx-chips">
              {card.priority && <span className={`kbx-chip prio-${card.priority}`}>{t("kanban.card.priorityChip", { priority: priorityLabel(card.priority) })}</span>}
              {card.due && <span className="kbx-chip mono">{t("kanban.card.due", { date: card.due })}</span>}
              {card.labels?.map((l) => <span key={l} className="kbx-chip">#{l}</span>)}
              {card.assignees?.map((a) => <span key={a} className="kbx-chip" title={a}>@{assigneeLabel(a).replace(/^@/, "")}</span>)}
            </div>
          )}
          <div className="kbx-md">
            {card.body?.trim() ? <RichMarkdown text={card.body} onVaultLink={setPreviewPath} onToggleTask={(line) => { const next = toggleTaskLine(card.body ?? "", line); if (next !== card.body) void run(() => kanban.patchCard(boardPath, card.id, { body: next })); }} /> : <p className="kbx-empty">{t("kanban.card.noBody")}</p>}
          </div>
          <section className="kbx-comments" aria-label={t("kanban.comments.title")}>
            <h4 className="kbx-comments-title">{t("kanban.comments.title")}{written.length > 0 && <span className="kbx-comments-n">{written.length}</span>}
              {hasHistory && <button type="button" className="kbx-history-toggle" aria-pressed={!hideHistory} onClick={toggleHistory}>{t(hideHistory ? "kanban.history.show" : "kanban.history.hide")}</button>}
            </h4>
            {shown.length === 0 && <p className="kbx-empty">{t("kanban.comments.empty")}</p>}
            <ul className="kbx-comment-list">
              {shown.map((c) => c.event ? (
                <li key={c.id} className="kbx-event">
                  <span className="kbx-event-text"><strong title={c.event.by ?? c.author}>{eventAuthor(c, t, assigneeLabel)}</strong> {eventText(c, t, assigneeLabel)}</span>
                  <span className="mono">{fmtAt(c.at)}</span>
                </li>
              ) : (
                <li key={c.id} className={`kbx-comment${isBotEntry(c.author) ? " is-bot" : ""}`}>
                  <div className="kbx-comment-head">
                    <strong>{assigneeLabel(c.author)}</strong>
                    <span className="mono">{fmtAt(c.at)}</span>
                    <button type="button" className="kbx-comment-del" aria-label={t("kanban.comments.delete")} title={t("kanban.comments.delete")} disabled={busy}
                      onClick={() => void removeComment(card.id, c.id, assigneeLabel(c.author))}>×</button>
                  </div>
                  <div className="kbx-comment-text"><RichMarkdown text={c.text} onVaultLink={setPreviewPath} /></div>
                </li>
              ))}
            </ul>
            <form className="kbx-comment-form" onSubmit={(e) => { e.preventDefault(); const text = comment.trim(); if (text) void run(async () => { await kanban.addComment(boardPath, card.id, text); setComment(""); }); }}>
              <Input value={comment} onChange={(e) => setComment(e.target.value)} placeholder={t("kanban.comments.placeholder")} maxLength={4000} />
              <Button variant="secondary" type="submit" disabled={busy || !comment.trim()}>{t("kanban.comments.send")}</Button>
            </form>
          </section>
        </div>
      )}
      {previewPath && <VaultPreview path={previewPath} onClose={() => setPreviewPath(null)} />}
    </Dialog>
  );
}
