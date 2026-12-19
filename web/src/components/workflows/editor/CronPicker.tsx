// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useMemo } from "react";
import { useT } from "../../../i18n";
import { Combobox } from "../../Popover";
import { type ScheduleSpec, buildSchedule, nextRuns, parseSchedule } from "./cron";
import "../../../styles/editor.css";

const MODES: ScheduleSpec["mode"][] = ["minutes", "hourly", "daily", "weekdays", "weekly", "monthly", "custom"];
const pad = (n: number) => String(n).padStart(2, "0");

const DEFAULTS: Record<ScheduleSpec["mode"], ScheduleSpec> = {
  minutes: { mode: "minutes", n: 15 }, hourly: { mode: "hourly", minute: 0 }, daily: { mode: "daily", hour: 9, minute: 0 },
  weekdays: { mode: "weekdays", hour: 9, minute: 0 }, weekly: { mode: "weekly", days: [1], hour: 9, minute: 0 },
  monthly: { mode: "monthly", day: 1, hour: 9, minute: 0 }, custom: { mode: "custom", expr: "0 9 * * *" },
};

interface Props { value: string; onChange: (schedule: string) => void }

/** Agenda por presets (a cada N min, diário, dias úteis…) com avançado (cron), texto legível e próximas execuções. */
export function CronPicker({ value, onChange }: Props) {
  const { t, lang } = useT();
  const { spec, tz } = useMemo(() => parseSchedule(value || buildSchedule(DEFAULTS.daily)), [value]);
  const emit = (s: ScheduleSpec, z = tz) => onChange(buildSchedule(s, z));
  const runs = useMemo(() => nextRuns(value || buildSchedule(DEFAULTS.daily), 5), [value]);
  const time = "hour" in spec ? `${pad(spec.hour)}:${pad(spec.minute)}` : "";
  const setTime = (s: string) => {
    const m = /^(\d{2}):(\d{2})$/.exec(s);
    if (m && "hour" in spec) emit({ ...spec, hour: Number(m[1]), minute: Number(m[2]) });
  };
  const days = (d: number[]) => d.map((x) => t(`workflows.ed.cron.wd.${x}` as never)).join(", ");
  const summary = (() => {
    switch (spec.mode) {
      case "minutes": return t("workflows.ed.cron.sum.minutes", { n: spec.n });
      case "hourly": return t("workflows.ed.cron.sum.hourly", { minute: pad(spec.minute) });
      case "daily": return t("workflows.ed.cron.sum.daily", { time });
      case "weekdays": return t("workflows.ed.cron.sum.weekdays", { time });
      case "weekly": return t("workflows.ed.cron.sum.weekly", { days: days(spec.days), time });
      case "monthly": return t("workflows.ed.cron.sum.monthly", { day: spec.day, time });
      default: return t("workflows.ed.cron.sum.custom");
    }
  })();
  const fmt = new Intl.DateTimeFormat(lang, { dateStyle: "medium", timeStyle: "short", timeZone: tz || "UTC" });

  return (
    <div className="cron">
      <Combobox aria-label={t("workflows.ed.cron.mode.custom")} value={spec.mode}
        options={MODES.map((m) => ({ value: m, label: t(`workflows.ed.cron.mode.${m}` as never) }))}
        onChange={(m) => emit(m === "custom" ? { mode: "custom", expr: buildSchedule(spec) } : DEFAULTS[m as ScheduleSpec["mode"]])} />
      {spec.mode === "minutes" && (
        <div className="field"><label htmlFor="cron-n">{t("workflows.ed.cron.n")}</label>
          <input id="cron-n" className="input" type="number" min={1} max={59} value={spec.n}
            onChange={(e) => emit({ mode: "minutes", n: Math.max(1, Math.min(59, Number(e.target.value) || 1)) })} /></div>
      )}
      {spec.mode === "hourly" && (
        <div className="field"><label htmlFor="cron-m">{t("workflows.ed.cron.minute")}</label>
          <input id="cron-m" className="input" type="number" min={0} max={59} value={spec.minute}
            onChange={(e) => emit({ mode: "hourly", minute: Math.max(0, Math.min(59, Number(e.target.value) || 0)) })} /></div>
      )}
      {(spec.mode === "daily" || spec.mode === "weekdays" || spec.mode === "weekly" || spec.mode === "monthly") && (
        <div className="field"><label htmlFor="cron-t">{t("workflows.ed.cron.time")}</label>
          <input id="cron-t" className="input" type="time" value={time} onChange={(e) => setTime(e.target.value)} /></div>
      )}
      {spec.mode === "weekly" && (
        <div className="field"><span className="label">{t("workflows.ed.cron.days")}</span>
          <div className="seg" role="group" aria-label={t("workflows.ed.cron.days")}>
            {[1, 2, 3, 4, 5, 6, 0].map((d) => {
              const on = spec.days.includes(d);
              return (
                <button key={d} type="button" aria-pressed={on} className={on ? "active" : ""}
                  onClick={() => { const next = on ? spec.days.filter((x) => x !== d) : [...spec.days, d]; if (next.length) emit({ ...spec, days: next }); }}>
                  {t(`workflows.ed.cron.wd.${d}` as never)}
                </button>
              );
            })}
          </div></div>
      )}
      {spec.mode === "monthly" && (
        <div className="field"><label htmlFor="cron-d">{t("workflows.ed.cron.dayOfMonth")}</label>
          <input id="cron-d" className="input" type="number" min={1} max={31} value={spec.day}
            onChange={(e) => emit({ ...spec, day: Math.max(1, Math.min(31, Number(e.target.value) || 1)) })} /></div>
      )}
      {spec.mode === "custom" && (
        <div className="field"><label htmlFor="cron-x">{t("workflows.ed.cron.expr")}</label>
          <input id="cron-x" className={`input mono ${runs === null ? "invalid" : ""}`} value={spec.expr} spellCheck={false}
            onChange={(e) => onChange(buildSchedule({ mode: "custom", expr: e.target.value }, tz))} /></div>
      )}
      <div className="field"><label htmlFor="cron-z">{t("workflows.ed.cron.tz")}</label>
        <input id="cron-z" className="input" value={tz} placeholder="UTC" onChange={(e) => emit(spec, e.target.value.trim())} />
        <span className="help">{t("workflows.ed.cron.tzHint")}</span></div>
      <p className="cron-summary" aria-live="polite">{runs === null ? <span className="error-text">{t("workflows.ed.cron.invalid")}</span> : summary}</p>
      {runs && runs.length > 0 && (
        <div><span className="label">{t("workflows.ed.cron.next")}</span>
          <ul className="cron-next">{runs.map((d) => <li key={d.getTime()}>{fmt.format(d)}</li>)}</ul></div>
      )}
    </div>
  );
}
