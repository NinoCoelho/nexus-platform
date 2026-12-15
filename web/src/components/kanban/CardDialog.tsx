import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { errorMessage, t, useT } from "../../i18n";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { useNotifications } from "../notifications/NotificationsProvider";
import { kanban, type Card, type Lane, type Priority } from "./api";

export const PRIORITIES: Priority[] = ["low", "med", "high", "urgent"];
export const priorityLabel = (p: Priority): string => t(`kanban.priority.${p}`);
export const statusLabel = (s: "running" | "done" | "failed"): string => t(`kanban.status.${s}`);

const csv = (s: string) => s.split(",").map((x) => x.trim().replace(/^[#@]/, "")).filter(Boolean);

interface Props {
  boardPath: string;
  lanes: Lane[];
  /** Card existente; ausente = criação. */
  card?: Card;
  /** Coluna do card (ou a inicial, na criação). */
  laneId: string;
  onClose: () => void;
  /** Algo mudou no servidor: recarregar o board. */
  onChanged: () => void | Promise<void>;
  onDelete: (card: Card) => void;
  onActivity: (card: Card) => void;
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
  const [assignees, setAssignees] = useState((card?.assignees ?? []).join(", "));
  const [lane, setLane] = useState(laneId);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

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
      const meta = { due: due || null, priority, labels: csv(labels), assignees: csv(assignees) };
      if (!card) {
        const made = await kanban.addCard(boardPath, { lane, title: title.trim(), body });
        if (due || priority || labels.trim() || assignees.trim()) await kanban.patchCard(boardPath, made.id, meta);
      } else {
        await kanban.patchCard(boardPath, card.id, {
          title: title.trim() || card.title,
          body,
          ...meta,
          ...(lane !== laneId ? { lane } : {}),
        });
      }
    }, true);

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
      <Button variant="destructive" disabled={busy} onClick={() => card && onDelete(card)}>{t("kanban.action.delete")}</Button>
      <span className="kbx-spacer" />
      {card?.session_id && <Button variant="ghost" onClick={() => onActivity(card)}>{t("kanban.card.activity")}</Button>}
      {card?.session_id && (
        <Button variant="ghost" onClick={() => { onClose(); openSession(card.session_id!); }}>{t("kanban.card.openChat")}</Button>
      )}
      {card && st === "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.cancelCard(boardPath, card.id))}>{t("kanban.card.stop")}</Button>
      )}
      {card && st !== "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.dispatchCard(boardPath, card.id))}>
          {st ? t("kanban.card.runAgain") : t("kanban.card.runAgent")}
        </Button>
      )}
      <Button variant="ghost" onClick={onClose}>{t("kanban.action.close")}</Button>
      <Button variant="primary" onClick={() => setEdit(true)}>{t("kanban.action.edit")}</Button>
    </>
  );

  return (
    <Dialog open wide title={create ? t("kanban.card.new") : edit ? t("kanban.card.edit") : (card?.title ?? "")} onClose={onClose} actions={actions}>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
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
              <Input value={assignees} onChange={(e) => setAssignees(e.target.value)} placeholder={t("kanban.card.assigneesPlaceholder")} />
            </label>
          </div>
          <label className="kbx-field">
            <span>{t("kanban.card.labels")}</span>
            <Input value={labels} onChange={(e) => setLabels(e.target.value)} placeholder={t("kanban.card.labelsPlaceholder")} />
          </label>
          <div className="kbx-field">
            <span className="kbx-tabs">
              {t("kanban.card.description")}
              <button type="button" className={`kbx-tab${!preview ? " on" : ""}`} onClick={() => setPreview(false)}>{t("kanban.card.write")}</button>
              <button type="button" className={`kbx-tab${preview ? " on" : ""}`} onClick={() => setPreview(true)}>{t("kanban.card.preview")}</button>
            </span>
            {preview ? (
              <div className="kbx-md kbx-preview">{body.trim() ? <RichMarkdown text={body} /> : <em>{t("kanban.card.nothingToPreview")}</em>}</div>
            ) : (
              <textarea className="input kbx-textarea" rows={9} value={body} onChange={(e) => setBody(e.target.value)} placeholder={t("kanban.card.bodyPlaceholder")} />
            )}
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
              {card.assignees?.map((a) => <span key={a} className="kbx-chip">@{a}</span>)}
            </div>
          )}
          <div className="kbx-md">
            {card.body?.trim() ? <RichMarkdown text={card.body} /> : <p className="kbx-empty">{t("kanban.card.noBody")}</p>}
          </div>
        </div>
      )}
    </Dialog>
  );
}
