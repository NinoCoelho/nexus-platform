// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { useT } from "../../i18n";
import {
  type CustomRepeat,
  type RepeatFreq,
  type RepeatPreset,
  FREQS,
  REPEAT_PRESETS,
  WEEKDAY_CODES,
  customToRRule,
  freqLabel,
  presetLabel,
  presetToRRule,
  rruleToPreset,
} from "./rrule";
import { dowShort, weekDays } from "./dates";

interface Props {
  value: string;
  onChange: (rrule: string) => void;
}

/** Seletor de recorrência: presets + editor inline para o caso personalizado. */
export default function RepeatPicker({ value, onChange }: Props) {
  const { t } = useT();
  const parsed = rruleToPreset(value);
  const [forceCustom, setForceCustom] = useState(false);
  const preset: RepeatPreset = forceCustom ? "custom" : parsed.preset;
  const custom: CustomRepeat = parsed.custom;

  function setCustom(next: CustomRepeat) {
    setForceCustom(true);
    onChange(customToRRule(next));
  }

  function pick(p: RepeatPreset) {
    if (p === "custom") {
      setForceCustom(true);
      onChange(customToRRule(custom));
    } else {
      setForceCustom(false);
      onChange(presetToRRule(p));
    }
  }

  return (
    <div className="calx-repeat">
      <select className="input" aria-label={t("calendar.repeat.aria")} value={preset} onChange={(e) => pick(e.target.value as RepeatPreset)}>
        {REPEAT_PRESETS.map((p) => <option key={p} value={p}>{presetLabel(p)}</option>)}
      </select>
      {preset === "custom" && (
        <div className="calx-custom">
          <span>{t("calendar.repeat.every")}</span>
          <input
            className="input calx-num"
            type="number"
            min={1}
            max={99}
            aria-label={t("calendar.repeat.interval")}
            value={custom.interval}
            onChange={(e) => setCustom({ ...custom, interval: Math.max(1, Math.min(99, parseInt(e.target.value, 10) || 1)) })}
          />
          <select
            className="input"
            aria-label={t("calendar.repeat.freq")}
            value={custom.freq}
            onChange={(e) => setCustom({ ...custom, freq: e.target.value as RepeatFreq })}
          >
            {FREQS.map((f) => (
              <option key={f} value={f}>{freqLabel(f, custom.interval)}</option>
            ))}
          </select>
          {custom.freq === "WEEKLY" && (
            <div className="calx-days" role="group" aria-label={t("calendar.repeat.weekdays")}>
              {weekDays().map((d) => {
                const code = WEEKDAY_CODES[d.getDay()];
                const on = custom.byday.includes(code);
                return (
                  <button
                    key={code}
                    type="button"
                    className={on ? "on" : ""}
                    aria-pressed={on}
                    onClick={() => setCustom({ ...custom, byday: on ? custom.byday.filter((x) => x !== code) : [...custom.byday, code] })}
                  >
                    {dowShort(d)}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
