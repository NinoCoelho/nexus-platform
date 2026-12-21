// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Small shared pieces of the Collaboration screens.

import { fmtDate, fmtDateTime, useT, type I18nKey } from "../../i18n";
import { ROLES, initials, relativeTime, type Role } from "./model";

export type Guard = (fn: () => Promise<void>) => Promise<void>;

export function Avatar({ label }: { label: string }) {
  return <span className="co-avatar" aria-hidden>{initials(label)}</span>;
}

/** Role dropdown; the option text already says what the role allows. */
export function RoleSelect({ value, onChange, label }: { value: Role; onChange: (r: Role) => void; label?: string }) {
  const { t } = useT();
  return (
    <select className="co-role" value={value} aria-label={label ?? t("collab.role.label")} onChange={(e) => onChange(e.target.value as Role)}>
      {ROLES.map((r) => <option key={r} value={r}>{t(`collab.role.${r}.option` as I18nKey)}</option>)}
    </select>
  );
}

export function RoleBadge({ role }: { role: Role }) {
  const { t } = useT();
  return <span className={`co-role-badge co-role-${role}`} title={t(`collab.role.${role}.desc` as I18nKey)}>{t(`collab.role.${role}` as I18nKey)}</span>;
}

export function When({ iso }: { iso: string }) {
  const { t } = useT();
  const r = relativeTime(iso);
  const utc = iso.includes("T") && !/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? `${iso}Z` : iso;
  const text = r.key === "date" ? fmtDate(utc) : t(`collab.time.${r.key}` as I18nKey, { n: r.n });
  return <time className="co-when" dateTime={utc} title={fmtDateTime(utc)}>{text}</time>;
}

/** Heading + one-line explanation, used at the top of every pane. */
export function PaneIntro({ title, text, action }: { title: string; text: string; action?: React.ReactNode }) {
  return (
    <header className="co-intro">
      <div>
        <h3>{title}</h3>
        <p className="co-hint">{text}</p>
      </div>
      {action}
    </header>
  );
}

export function Empty({ title, text, action }: { title: string; text: string; action?: React.ReactNode }) {
  return (
    <div className="co-empty">
      <strong>{title}</strong>
      <p>{text}</p>
      {action}
    </div>
  );
}
