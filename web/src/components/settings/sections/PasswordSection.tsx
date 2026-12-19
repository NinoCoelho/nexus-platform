// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Password" settings section: changes one's own password (asks for the current one).
// The account's other sessions are ended; this one stays open.

import { useState } from "react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { toast } from "../../ui";

export function PasswordSection() {
  const { t } = useT();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const mismatch = confirm !== "" && next !== confirm;
  const canSave = current !== "" && next.length >= 8 && next === confirm && !saving;

  async function save() {
    setError("");
    setSaving(true);
    try {
      await api("POST", "/auth/password", { current_password: current, new_password: next });
      setCurrent("");
      setNext("");
      setConfirm("");
      toast(t("settings.password.saved"));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>{t("settings.password.title")}</h3>
        <p className="muted settings-help">{t("settings.password.help")}</p>
        <form
          className="settings-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (canSave) void save();
          }}
        >
          <label className="settings-field">
            <span>{t("settings.password.current")}</span>
            <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>{t("settings.password.new")}</span>
            <input type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>{t("settings.password.confirm")}</span>
            <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </label>
          {mismatch && <p className="error">{t("settings.password.mismatch")}</p>}
          <Button variant="primary" size="compact" type="submit" disabled={!canSave}>
            {t("settings.password.save")}
          </Button>
        </form>
      </section>
    </>
  );
}
