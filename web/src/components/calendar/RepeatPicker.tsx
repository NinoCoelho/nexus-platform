import { useState } from "react";
import {
  type CustomRepeat,
  type RepeatFreq,
  type RepeatPreset,
  FREQ_LABEL,
  REPEAT_PRESETS,
  WEEKDAYS,
  customToRRule,
  presetToRRule,
  rruleToPreset,
} from "./rrule";

interface Props {
  value: string;
  onChange: (rrule: string) => void;
}

/** Seletor de recorrência: presets + editor inline para o caso personalizado. */
export default function RepeatPicker({ value, onChange }: Props) {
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
      <select className="input" aria-label="repetição" value={preset} onChange={(e) => pick(e.target.value as RepeatPreset)}>
        {REPEAT_PRESETS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
      {preset === "custom" && (
        <div className="calx-custom">
          <span>A cada</span>
          <input
            className="input calx-num"
            type="number"
            min={1}
            max={99}
            aria-label="intervalo"
            value={custom.interval}
            onChange={(e) => setCustom({ ...custom, interval: Math.max(1, Math.min(99, parseInt(e.target.value, 10) || 1)) })}
          />
          <select
            className="input"
            aria-label="frequência"
            value={custom.freq}
            onChange={(e) => setCustom({ ...custom, freq: e.target.value as RepeatFreq })}
          >
            {(Object.keys(FREQ_LABEL) as RepeatFreq[]).map((f) => (
              <option key={f} value={f}>{FREQ_LABEL[f][custom.interval > 1 ? 1 : 0]}</option>
            ))}
          </select>
          {custom.freq === "WEEKLY" && (
            <div className="calx-days" role="group" aria-label="dias da semana">
              {WEEKDAYS.map((d) => {
                const on = custom.byday.includes(d.code);
                return (
                  <button
                    key={d.code}
                    type="button"
                    className={on ? "on" : ""}
                    aria-pressed={on}
                    onClick={() => setCustom({ ...custom, byday: on ? custom.byday.filter((x) => x !== d.code) : [...custom.byday, d.code] })}
                  >
                    {d.label}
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
