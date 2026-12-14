import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import type { CalendarEvent, CalendarSummary, EventStatus, EventTrigger } from "./api";
import { occurrenceDate, parseEventDate, toDateKey, toIsoUtc, toLocalInput } from "./dates";
import RepeatPicker from "./RepeatPicker";

export interface EventDraft {
  path: string;
  title: string;
  body: string;
  start: string;
  end: string | null;
  status: EventStatus;
  trigger: EventTrigger | "";
  rrule: string;
  all_day: boolean;
  fire_from: string | null;
  fire_to: string | null;
  fire_every_min: number | null;
  model: string | null;
  assignee: string | null;
  remind_before_min: number | null;
}

const STATUS_LABEL: Record<EventStatus, string> = {
  scheduled: "Agendado",
  triggered: "Disparado",
  done: "Concluído",
  failed: "Falhou",
  missed: "Perdido",
  cancelled: "Cancelado",
};

const REMIND_OPTIONS: [string, string][] = [
  ["", "No horário de início"],
  ["5", "5 min antes"],
  ["10", "10 min antes"],
  ["15", "15 min antes"],
  ["30", "30 min antes"],
  ["60", "1 hora antes"],
  ["120", "2 horas antes"],
  ["1440", "1 dia antes"],
];

interface Props {
  event?: CalendarEvent;
  defaultStart: Date;
  defaultDurationMin: number;
  calendars: CalendarSummary[];
  defaultPath: string;
  onSave: (draft: EventDraft) => void;
  onDelete?: () => void;
  onFire?: () => void;
  onClose: () => void;
}

export default function EventDialog({
  event: ev, defaultStart, defaultDurationMin, calendars, defaultPath, onSave, onDelete, onFire, onClose,
}: Props) {
  // Em eventos recorrentes mostramos/editamos a série pelo início do registro.
  const startDate = ev ? parseEventDate(ev.start) : defaultStart;
  const endDate = ev?.end ? parseEventDate(ev.end) : new Date(startDate.getTime() + defaultDurationMin * 60_000);
  const [path, setPath] = useState(ev?.path ?? defaultPath);
  const [title, setTitle] = useState(ev?.title ?? "");
  const [body, setBody] = useState(ev?.body ?? "");
  const [allDay, setAllDay] = useState(!!ev?.all_day);
  const [start, setStart] = useState(toLocalInput(startDate));
  const [end, setEnd] = useState(toLocalInput(endDate));
  const [hasEnd, setHasEnd] = useState(ev ? !!ev.end : true);
  const [rrule, setRrule] = useState(ev?.rrule ?? "");
  const [status, setStatus] = useState<EventStatus>(ev?.status ?? "scheduled");
  const [agent, setAgent] = useState(ev?.assignee?.includes("agent") ?? false);
  const [user, setUser] = useState(ev?.assignee?.includes("user") ?? false);
  const [remind, setRemind] = useState(ev?.remind_before_min != null ? String(ev.remind_before_min) : "");
  const [trigger, setTrigger] = useState<EventTrigger | "">((ev?.trigger as EventTrigger | null) ?? "");
  const [model, setModel] = useState(ev?.model ?? "");
  const [fireFrom, setFireFrom] = useState(ev?.fire_from ?? "");
  const [fireTo, setFireTo] = useState(ev?.fire_to ?? "");
  const [fireEvery, setFireEvery] = useState(ev?.fire_every_min ? String(ev.fire_every_min) : "");

  const occ = ev?.occurrence_start ? occurrenceDate(ev) : null;
  const valid = title.trim() !== "" && path !== "" && !Number.isNaN(new Date(start).getTime());

  function submit() {
    if (!valid) return;
    const roles = [agent && "agent", user && "user"].filter(Boolean) as string[];
    const everyNum = fireEvery.trim() ? Math.max(1, Math.min(1440, parseInt(fireEvery, 10) || 0)) : 0;
    const remindNum = remind === "" ? null : Math.max(0, parseInt(remind, 10) || 0);
    onSave({
      path,
      title: title.trim(),
      body,
      start: allDay ? start.slice(0, 10) : toIsoUtc(new Date(start)),
      end: hasEnd ? (allDay ? end.slice(0, 10) : toIsoUtc(new Date(end))) : null,
      status,
      trigger: agent ? trigger : "",
      rrule: rrule.trim(),
      all_day: allDay,
      fire_from: agent && allDay && fireFrom ? fireFrom : null,
      fire_to: agent && allDay && fireTo ? fireTo : null,
      fire_every_min: agent && allDay && everyNum > 0 ? everyNum : null,
      model: agent && model.trim() ? model.trim() : null,
      assignee: roles.length ? roles.join(",") : null,
      // sem "user" não há alarme; com "user" vazio = no horário de início
      remind_before_min: user ? remindNum : null,
    });
  }

  const dateType = allDay ? "date" : "datetime-local";
  const val = (s: string) => (allDay ? s.slice(0, 10) : s);

  return (
    <Dialog
      open
      wide
      title={ev ? "Editar evento" : "Novo evento"}
      onClose={onClose}
      actions={
        <>
          {ev && onDelete && (
            <Button variant="destructive" onClick={onDelete} style={{ marginRight: "auto" }}>Excluir</Button>
          )}
          {ev && onFire && agent && (status === "scheduled" || status === "missed") && (
            <Button variant="secondary" onClick={onFire}>Disparar agora</Button>
          )}
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={submit} disabled={!valid}>Salvar</Button>
        </>
      }
    >
      <div className="calx-form">
        <Input aria-label="título" placeholder="Título do evento" value={title} onChange={(e) => setTitle(e.target.value)} />

        <label className="calx-field">
          <span>Calendário</span>
          <select className="input" value={path} disabled={!!ev} onChange={(e) => setPath(e.target.value)}>
            {calendars.map((c) => <option key={c.path} value={c.path}>{c.title || c.path}</option>)}
          </select>
        </label>

        <label className="calx-check">
          <input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} /> Dia inteiro
        </label>

        <div className="calx-row">
          <label className="calx-field">
            <span>Início</span>
            <Input type={dateType} value={val(start)} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="calx-field">
            <span>Fim</span>
            <Input type={dateType} value={val(end)} disabled={!hasEnd} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="calx-check">
            <input type="checkbox" checked={hasEnd} onChange={(e) => setHasEnd(e.target.checked)} /> Tem fim
          </label>
        </div>

        <div className="calx-row">
          <div className="calx-field">
            <span>Repetição</span>
            <RepeatPicker value={rrule} onChange={setRrule} />
          </div>
          <label className="calx-field">
            <span>Situação</span>
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value as EventStatus)}>
              {(Object.keys(STATUS_LABEL) as EventStatus[]).map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}
            </select>
          </label>
        </div>
        {ev && rrule && occ && (
          <p className="calx-hint">
            Série recorrente: alterações de horário valem para a série toda. Marcar como concluído vale só
            para a ocorrência de {toDateKey(occ).split("-").reverse().join("/")}.
          </p>
        )}

        <fieldset className="calx-fieldset">
          <legend>Alarme</legend>
          <label className="calx-check">
            <input type="checkbox" checked={user} onChange={(e) => setUser(e.target.checked)} /> Avisar-me (notificação)
          </label>
          {user && (
            <label className="calx-field">
              <span>Quando avisar</span>
              <select className="input" value={remind} onChange={(e) => setRemind(e.target.value)}>
                {REMIND_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
          )}
        </fieldset>

        <fieldset className="calx-fieldset">
          <legend>Agente</legend>
          <label className="calx-check">
            <input type="checkbox" checked={agent} onChange={(e) => setAgent(e.target.checked)} />
            Executar o agente automaticamente (as notas viram contexto)
          </label>
          {agent && (
            <>
              <div className="calx-row">
                <label className="calx-field">
                  <span>Disparo</span>
                  <select className="input" value={trigger} onChange={(e) => setTrigger(e.target.value as EventTrigger | "")}>
                    <option value="">Herdar do calendário</option>
                    <option value="on_start">No início</option>
                    <option value="off">Desligado</option>
                  </select>
                </label>
                <label className="calx-field">
                  <span>Modelo</span>
                  <Input placeholder="padrão" value={model} onChange={(e) => setModel(e.target.value)} />
                </label>
              </div>
              {allDay && (
                <div className="calx-row">
                  <label className="calx-field"><span>Janela: de</span><Input type="time" value={fireFrom} onChange={(e) => setFireFrom(e.target.value)} /></label>
                  <label className="calx-field"><span>até</span><Input type="time" value={fireTo} onChange={(e) => setFireTo(e.target.value)} /></label>
                  <label className="calx-field">
                    <span>a cada (min)</span>
                    <Input type="number" min={1} max={1440} placeholder="30" value={fireEvery} onChange={(e) => setFireEvery(e.target.value)} />
                  </label>
                </div>
              )}
            </>
          )}
        </fieldset>

        <label className="calx-field">
          <span>Notas</span>
          <textarea className="input calx-notes" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
      </div>
    </Dialog>
  );
}
