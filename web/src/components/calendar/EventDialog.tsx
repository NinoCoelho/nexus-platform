// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { fmtDate, useT } from "../../i18n";
import { AssigneePicker, botHandle, isBotEntry } from "../common/AssigneePicker";
import type { CalendarEvent, CalendarSummary, EventStatus, EventTrigger } from "./api";
import { occurrenceDate, parseEventDate, toIsoUtc, toLocalInput } from "./dates";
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
  /** E-mails of other people (only people with access to the calendar are offered). */
  people: string[];
  /** @handle of the bot that runs the event, or null. */
  bot: string | null;
  remind_before_min: number | null;
}

const STATUSES: EventStatus[] = ["scheduled", "triggered", "done", "failed", "missed", "cancelled"];

interface Props {
  event?: CalendarEvent;
  defaultStart: Date;
  defaultDurationMin: number;
  calendars: CalendarSummary[];
  defaultPath: string;
  onSave: (draft: EventDraft) => void;
  onDelete?: () => void;
  onFire?: () => void;
  /** Mark done / reopen (this occurrence, for a series). */
  onToggleComplete?: () => void;
  onClose: () => void;
}

export default function EventDialog({
  event: ev, defaultStart, defaultDurationMin, calendars, defaultPath, onSave, onDelete, onFire, onToggleComplete, onClose,
}: Props) {
  const { t } = useT();
  const remindOptions: [string, string][] = [
    ["", t("calendar.remind.start")],
    ["5", t("calendar.remind.min", { n: 5 })],
    ["10", t("calendar.remind.min", { n: 10 })],
    ["15", t("calendar.remind.min", { n: 15 })],
    ["30", t("calendar.remind.min", { n: 30 })],
    ["60", t("calendar.remind.h1")],
    ["120", t("calendar.remind.h2")],
    ["1440", t("calendar.remind.d1")],
  ];
  // For recurring events we show/edit the series by the record's start.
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
  // People and the (single) bot share one picker; entries are e-mails or "bot:<handle>".
  const [assignees, setAssignees] = useState<string[]>([
    ...(ev?.people ?? []),
    ...(ev?.bot ? [`bot:${ev.bot}`] : []),
  ]);
  const [remind, setRemind] = useState(ev?.remind_before_min != null ? String(ev.remind_before_min) : "");
  const [trigger, setTrigger] = useState<EventTrigger | "">((ev?.trigger as EventTrigger | null) ?? "");
  const [model, setModel] = useState(ev?.model ?? "");
  const [fireFrom, setFireFrom] = useState(ev?.fire_from ?? "");
  const [fireTo, setFireTo] = useState(ev?.fire_to ?? "");
  const [fireEvery, setFireEvery] = useState(ev?.fire_every_min ? String(ev.fire_every_min) : "");

  // A bot assignee makes the event run by itself, so the run options apply even with no "agent" tick.
  const runs = agent || assignees.some(isBotEntry);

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
      trigger: runs ? trigger : "",
      rrule: rrule.trim(),
      all_day: allDay,
      fire_from: runs && allDay && fireFrom ? fireFrom : null,
      fire_to: runs && allDay && fireTo ? fireTo : null,
      fire_every_min: runs && allDay && everyNum > 0 ? everyNum : null,
      model: runs && model.trim() ? model.trim() : null,
      assignee: roles.length ? roles.join(",") : null,
      people: assignees.filter((a) => !isBotEntry(a)),
      bot: assignees.filter(isBotEntry).map(botHandle)[0] ?? null,
      // without "user" there is no alarm; with an empty "user" = at the start time
      remind_before_min: user ? remindNum : null,
    });
  }

  const dateType = allDay ? "date" : "datetime-local";
  const val = (s: string) => (allDay ? s.slice(0, 10) : s);

  return (
    <Dialog
      open
      wide
      title={ev ? t("calendar.form.edit") : t("calendar.form.new")}
      onClose={onClose}
      actions={
        <>
          {ev && onDelete && (
            <Button variant="destructive" onClick={onDelete} style={{ marginRight: "auto" }}>{t("calendar.action.delete")}</Button>
          )}
          {ev && onToggleComplete && (
            <Button variant="secondary" onClick={onToggleComplete}>
              {(ev.completed ?? ev.status === "done") ? t("calendar.action.reopen") : t("calendar.action.complete")}
            </Button>
          )}
          {ev && onFire && runs && (status === "scheduled" || status === "missed") && (
            <Button variant="secondary" onClick={onFire}>{t("calendar.form.fire")}</Button>
          )}
          <Button variant="ghost" onClick={onClose}>{t("calendar.action.cancel")}</Button>
          <Button variant="primary" onClick={submit} disabled={!valid}>{t("calendar.action.save")}</Button>
        </>
      }
    >
      <div className="calx-form">
        <Input aria-label={t("calendar.form.titleAria")} placeholder={t("calendar.form.titlePlaceholder")} value={title} onChange={(e) => setTitle(e.target.value)} />

        <label className="calx-field">
          <span>{t("calendar.form.calendar")}</span>
          <select className="input" value={path} disabled={!!ev} onChange={(e) => setPath(e.target.value)}>
            {calendars.map((c) => <option key={c.path} value={c.path}>{c.title || c.path}</option>)}
          </select>
        </label>

        <label className="calx-check">
          <input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} /> {t("calendar.form.allDay")}
        </label>

        <div className="calx-row">
          <label className="calx-field">
            <span>{t("calendar.form.start")}</span>
            <Input type={dateType} value={val(start)} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="calx-field">
            <span>{t("calendar.form.end")}</span>
            <Input type={dateType} value={val(end)} disabled={!hasEnd} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="calx-check">
            <input type="checkbox" checked={hasEnd} onChange={(e) => setHasEnd(e.target.checked)} /> {t("calendar.form.hasEnd")}
          </label>
        </div>

        <div className="calx-row">
          <div className="calx-field">
            <span>{t("calendar.form.repeat")}</span>
            <RepeatPicker value={rrule} onChange={setRrule} />
          </div>
          <label className="calx-field">
            <span>{t("calendar.form.status")}</span>
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value as EventStatus)}>
              {STATUSES.map((s) => <option key={s} value={s}>{t(`calendar.status.${s}`)}</option>)}
            </select>
          </label>
        </div>
        {ev?.completed_by && (ev.completed ?? ev.status === "done") && (
          <p className="calx-hint">{t("calendar.form.completedBy", { who: ev.completed_by })}</p>
        )}
        {ev && rrule && occ && (
          <p className="calx-hint">{t("calendar.form.seriesHint", { date: fmtDate(occ, { dateStyle: "short" }) })}</p>
        )}

        <fieldset className="calx-fieldset">
          <legend>{t("calendar.form.alarm")}</legend>
          <label className="calx-check">
            <input type="checkbox" checked={user} onChange={(e) => setUser(e.target.checked)} /> {t("calendar.form.notifyMe")}
          </label>
          {user && (
            <label className="calx-field">
              <span>{t("calendar.form.whenNotify")}</span>
              <select className="input" value={remind} onChange={(e) => setRemind(e.target.value)}>
                {remindOptions.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
          )}
        </fieldset>

        <div className="calx-field">
          <span>{t("calendar.form.assignees")}</span>
          <AssigneePicker value={assignees} onChange={setAssignees} path={path} maxBots={1} label={t("calendar.form.assignees")} />
          <small className="calx-hint">{t("calendar.form.assigneesHint")}</small>
        </div>

        <fieldset className="calx-fieldset">
          <legend>{t("calendar.form.agent")}</legend>
          <label className="calx-check">
            <input type="checkbox" checked={agent} onChange={(e) => setAgent(e.target.checked)} />
            {t("calendar.form.runAgent")}
          </label>
          {runs && (
            <>
              <div className="calx-row">
                <label className="calx-field">
                  <span>{t("calendar.form.trigger")}</span>
                  <select className="input" value={trigger} onChange={(e) => setTrigger(e.target.value as EventTrigger | "")}>
                    <option value="">{t("calendar.form.triggerInherit")}</option>
                    <option value="on_start">{t("calendar.form.triggerOnStart")}</option>
                    <option value="off">{t("calendar.form.triggerOff")}</option>
                  </select>
                </label>
                <label className="calx-field">
                  <span>{t("calendar.form.model")}</span>
                  <Input placeholder={t("calendar.form.modelPlaceholder")} value={model} onChange={(e) => setModel(e.target.value)} />
                </label>
              </div>
              {allDay && (
                <div className="calx-row">
                  <label className="calx-field"><span>{t("calendar.form.windowFrom")}</span><Input type="time" value={fireFrom} onChange={(e) => setFireFrom(e.target.value)} /></label>
                  <label className="calx-field"><span>{t("calendar.form.windowTo")}</span><Input type="time" value={fireTo} onChange={(e) => setFireTo(e.target.value)} /></label>
                  <label className="calx-field">
                    <span>{t("calendar.form.every")}</span>
                    <Input type="number" min={1} max={1440} placeholder="30" value={fireEvery} onChange={(e) => setFireEvery(e.target.value)} />
                  </label>
                </div>
              )}
            </>
          )}
        </fieldset>

        <label className="calx-field">
          <span>{t("calendar.form.notes")}</span>
          <textarea className="input calx-notes" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
      </div>
    </Dialog>
  );
}
