import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { useNotifications } from "../notifications/NotificationsProvider";
import { kanban, type Card, type Lane, type Priority } from "./api";

export const PRIORITY_LABEL: Record<Priority, string> = { low: "baixa", med: "média", high: "alta", urgent: "urgente" };
export const STATUS_LABEL = { running: "executando", done: "concluído", failed: "falhou" } as const;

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
      setErr(e instanceof Error ? e.message : String(e));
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

  const actions = edit ? (
    <>
      <Button variant="ghost" disabled={busy} onClick={() => (create ? onClose() : setEdit(false))}>Cancelar</Button>
      <Button variant="primary" loading={busy} disabled={create && !title.trim()} onClick={() => void save()}>
        {create ? "Criar card" : "Salvar"}
      </Button>
    </>
  ) : (
    <>
      <Button variant="destructive" disabled={busy} onClick={() => card && onDelete(card)}>Excluir</Button>
      <span className="kbx-spacer" />
      {card?.session_id && <Button variant="ghost" onClick={() => onActivity(card)}>Atividade</Button>}
      {card?.session_id && (
        <Button variant="ghost" onClick={() => { onClose(); openSession(card.session_id!); }}>Abrir no chat</Button>
      )}
      {card && st === "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.cancelCard(boardPath, card.id))}>Parar</Button>
      )}
      {card && st !== "running" && (
        <Button variant="secondary" disabled={busy} onClick={() => void run(() => kanban.dispatchCard(boardPath, card.id))}>
          {st ? "Executar de novo" : "Executar com agente"}
        </Button>
      )}
      <Button variant="ghost" onClick={onClose}>Fechar</Button>
      <Button variant="primary" onClick={() => setEdit(true)}>Editar</Button>
    </>
  );

  return (
    <Dialog open wide title={create ? "Novo card" : edit ? "Editar card" : (card?.title ?? "")} onClose={onClose} actions={actions}>
      {err && <p className="banner kbx-err" role="alert">{err}</p>}
      {edit ? (
        <form className="kbx-form" onSubmit={(e) => { e.preventDefault(); if (title.trim() || !create) void save(); }}>
          <label className="kbx-field">
            <span>Título</span>
            <Input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="título do card" />
          </label>
          <div className="kbx-grid">
            <label className="kbx-field">
              <span>Coluna</span>
              <select className="input" value={lane} onChange={(e) => setLane(e.target.value)}>
                {lanes.map((l) => <option key={l.id} value={l.id}>{l.title}</option>)}
              </select>
            </label>
            <label className="kbx-field">
              <span>Prazo</span>
              <input className="input" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            </label>
            <label className="kbx-field">
              <span>Prioridade</span>
              <select className="input" value={priority} onChange={(e) => setPriority(e.target.value as Priority | "")}>
                <option value="">sem prioridade</option>
                {(Object.keys(PRIORITY_LABEL) as Priority[]).map((p) => <option key={p} value={p}>{PRIORITY_LABEL[p]}</option>)}
              </select>
            </label>
            <label className="kbx-field">
              <span>Responsáveis</span>
              <Input value={assignees} onChange={(e) => setAssignees(e.target.value)} placeholder="ana, bruno" />
            </label>
          </div>
          <label className="kbx-field">
            <span>Etiquetas</span>
            <Input value={labels} onChange={(e) => setLabels(e.target.value)} placeholder="bug, backend" />
          </label>
          <div className="kbx-field">
            <span className="kbx-tabs">
              Descrição (markdown)
              <button type="button" className={`kbx-tab${!preview ? " on" : ""}`} onClick={() => setPreview(false)}>Escrever</button>
              <button type="button" className={`kbx-tab${preview ? " on" : ""}`} onClick={() => setPreview(true)}>Visualizar</button>
            </span>
            {preview ? (
              <div className="kbx-md kbx-preview">{body.trim() ? <RichMarkdown text={body} /> : <em>Nada para visualizar.</em>}</div>
            ) : (
              <textarea className="input kbx-textarea" rows={9} value={body} onChange={(e) => setBody(e.target.value)} placeholder="Detalhes, checklist (- [ ] item), links…" />
            )}
          </div>
        </form>
      ) : card && (
        <div className="kbx-view">
          <p className="kbx-sub">em <strong>{laneTitle}</strong>{st && <span className={`kbx-status ${st}`}>{STATUS_LABEL[st]}</span>}</p>
          {(card.priority || card.due || card.labels?.length || card.assignees?.length) && (
            <div className="kbx-chips">
              {card.priority && <span className={`kbx-chip prio-${card.priority}`}>prioridade {PRIORITY_LABEL[card.priority]}</span>}
              {card.due && <span className="kbx-chip mono">prazo {card.due}</span>}
              {card.labels?.map((l) => <span key={l} className="kbx-chip">#{l}</span>)}
              {card.assignees?.map((a) => <span key={a} className="kbx-chip">@{a}</span>)}
            </div>
          )}
          <div className="kbx-md">
            {card.body?.trim() ? <RichMarkdown text={card.body} /> : <p className="kbx-empty">Sem descrição. Use Editar para adicionar.</p>}
          </div>
        </div>
      )}
    </Dialog>
  );
}
