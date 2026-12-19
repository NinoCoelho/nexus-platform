// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// 1–5 star rating (accessible radiogroup). The external value is the stored
// 0..1 score (n stars = n/5); null = not rated. Clicking the active star
// again (or "clear") goes back to "not rated".

import { useRef, useState } from "react";
import { useT } from "../../i18n";
import { STAR_MAX, starMeaning, starsFromValue, valueFromStars } from "./modelDraft";

export function StarRating({
  label,
  value,
  onChange,
}: {
  label: string;
  /** Stored 0..1 score; null = not rated. */
  value: number | null;
  onChange: (next: number | null) => void;
}) {
  const { t } = useT();
  const stars = starsFromValue(value);
  const [hover, setHover] = useState<number | null>(null);
  const [focused, setFocused] = useState<number | null>(null);
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const shown = hover ?? focused ?? stars;

  function pick(n: number) {
    // Re-clicking the active star clears it; the original (float) value is only
    // replaced when the admin actually changes it.
    onChange(n === stars ? null : valueFromStars(n));
  }

  function move(n: number) {
    const t = Math.min(STAR_MAX, Math.max(1, n));
    onChange(valueFromStars(t));
    refs.current[t - 1]?.focus();
  }

  function onKeyDown(e: React.KeyboardEvent, n: number) {
    switch (e.key) {
      case "ArrowRight":
      case "ArrowUp":
        e.preventDefault();
        move(stars == null ? 1 : n + 1);
        break;
      case "ArrowLeft":
      case "ArrowDown":
        e.preventDefault();
        move(stars == null ? 1 : n - 1);
        break;
      case "Home":
        e.preventDefault();
        move(1);
        break;
      case "End":
        e.preventDefault();
        move(STAR_MAX);
        break;
      case "Delete":
      case "Backspace":
        e.preventDefault();
        onChange(null);
        break;
    }
  }

  return (
    <div className="star-rating">
      <div className="star-rating-row">
        <div
          className="star-rating-stars"
          role="radiogroup"
          aria-label={label}
          onMouseLeave={() => setHover(null)}
        >
          {Array.from({ length: STAR_MAX }, (_, i) => i + 1).map((n) => (
            <button
              key={n}
              ref={(el) => {
                refs.current[n - 1] = el;
              }}
              type="button"
              role="radio"
              aria-checked={stars === n}
              aria-label={t("admin.stars.aria", { label, n, max: STAR_MAX })}
              tabIndex={stars === n || (stars == null && n === 1) ? 0 : -1}
              className={`star${shown != null && n <= shown ? " on" : ""}`}
              onClick={() => pick(n)}
              onKeyDown={(e) => onKeyDown(e, n)}
              onMouseEnter={() => setHover(n)}
              onFocus={() => setFocused(n)}
              onBlur={() => setFocused(null)}
            >
              <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
                <path d="M10 2.2l2.4 5 5.4.7-4 3.8 1 5.4L10 14.4 5.2 17.1l1-5.4-4-3.8 5.4-.7z" />
              </svg>
            </button>
          ))}
        </div>
        <span className="star-rating-hint" aria-live="polite">
          {shown != null ? `${shown} — ${starMeaning(shown)}` : t("admin.stars.unrated")}
        </span>
        {stars != null && (
          <button type="button" className="star-rating-clear" onClick={() => onChange(null)}>
            {t("admin.stars.clear")}
          </button>
        )}
      </div>
    </div>
  );
}
