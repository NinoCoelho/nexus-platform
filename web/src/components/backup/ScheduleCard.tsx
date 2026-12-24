// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Automatic backup schedule. */
import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDate, useT } from "../../i18n";
import { SaveBar, SettingsCard, useDirtyForm } from "../admin/settingsKit";
import { Check, Field } from "./common";
import type { Destination, Schedule } from "./types";

const DEFAULTS: Schedule = {
  enabled: false,
  frequency: "daily",
  every_hours: 6,
  time: "03:00",
  weekday: 0,
  day: 1,
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
  destinations: [],
};

export function ScheduleCard({ schedule, destinations, onChanged }: {
  schedule: Partial<Schedule>; destinations: Destination[]; onChanged: () => void;
}) {
  const { t } = useT();
  const { value, setValue, dirty, load, discard, commit } = useDirtyForm<Schedule>(DEFAULTS);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const stored = JSON.stringify(schedule);
  useEffect(() => {
    load({ ...DEFAULTS, ...(JSON.parse(stored) as Partial<Schedule>) });
  }, [stored, load]);
  const set = (patch: Partial<Schedule>) => setValue({ ...value, ...patch });

  async function save() {
    setSaving(true);
    setError("");
    try {
      // destinations deleted since the last save are dropped
      await api("PUT", "/admin/backup/schedule", {
        ...value,
        destinations: value.destinations.filter((id) => destinations.some((d) => d.id === id)),
      });
      commit();
      setSaved(true);
      onChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  const number = (key: "every_hours" | "day", label: string, max: number) => (
    <Field label={label}>
      <input className="input" type="number" min={1} max={max} value={value[key]} onChange={(e) => set({ [key]: Number(e.target.value) })} />
    </Field>
  );

  return (
    <SettingsCard title={t("backup.schedule.title")}>
      <div className="wide bk-stack">
        <Check checked={value.enabled} onChange={(enabled) => set({ enabled })}>{t("backup.schedule.enabled")}</Check>
        <Field label={t("backup.schedule.frequency")}>
          <select className="input" value={value.frequency} onChange={(e) => set({ frequency: e.target.value as Schedule["frequency"] })}>
            <option value="hours">{t("backup.schedule.hours")}</option>
            <option value="daily">{t("backup.schedule.daily")}</option>
            <option value="weekly">{t("backup.schedule.weekly")}</option>
            <option value="monthly">{t("backup.schedule.monthly")}</option>
          </select>
        </Field>
        {value.frequency === "hours" && number("every_hours", t("backup.schedule.everyHours"), 168)}
        {value.frequency === "weekly" && (
          <Field label={t("backup.schedule.weekday")}>
            <select className="input" value={value.weekday} onChange={(e) => set({ weekday: Number(e.target.value) })}>
              {/* 2024-01-01 was a Monday; the server counts 0 = Monday */}
              {[0, 1, 2, 3, 4, 5, 6].map((i) => (
                <option key={i} value={i}>{fmtDate(new Date(2024, 0, 1 + i), { weekday: "long" })}</option>
              ))}
            </select>
          </Field>
        )}
        {value.frequency === "monthly" && number("day", t("backup.schedule.day"), 28)}
        {value.frequency !== "hours" && (
          <>
            <Field label={t("backup.schedule.time")}>
              <input className="input" type="time" value={value.time} onChange={(e) => set({ time: e.target.value })} />
            </Field>
            <Field label={t("backup.schedule.timezone")}>
              <input className="input" value={value.timezone} onChange={(e) => set({ timezone: e.target.value })} />
            </Field>
          </>
        )}
        {destinations.length > 0 && (
          <div className="bk-stack">
            <span className="bk-note">{t("backup.schedule.destinations")}</span>
            {destinations.map((d) => (
              <Check
                key={d.id}
                checked={value.destinations.includes(d.id)}
                onChange={(on) => set({ destinations: on ? [...value.destinations, d.id] : value.destinations.filter((x) => x !== d.id) })}
              >
                {d.id}
              </Check>
            ))}
          </div>
        )}
        <SaveBar dirty={dirty} saving={saving} saved={saved} label={t("common.save")} onSave={() => void save()} onDiscard={discard} />
        {error && <p className="error">{error}</p>}
      </div>
    </SettingsCard>
  );
}
