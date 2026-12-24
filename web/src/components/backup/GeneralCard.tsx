// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Instance name and what goes into a backup. */
import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { SaveBar, SettingsCard, useDirtyForm } from "../admin/settingsKit";
import { Check, Field } from "./common";
import type { Overview } from "./types";

export function GeneralCard({ data, onChanged }: { data: Overview; onChanged: () => void }) {
  const { t } = useT();
  const { value, setValue, dirty, load, discard, commit } = useDirtyForm({ instance_name: "", include_models: false });
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    load({ instance_name: data.instance_name, include_models: data.include_models });
  }, [data.instance_name, data.include_models, load]);

  async function save() {
    setSaving(true);
    setError("");
    try {
      await api("PUT", "/admin/backup/general", { ...value, instance_name: value.instance_name.trim() });
      commit();
      setSaved(true);
      onChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingsCard title={t("backup.general.title")}>
      <div className="wide bk-stack">
        <Field label={t("backup.general.name")} hint={t("backup.general.nameHint")}>
          <input className="input" maxLength={60} value={value.instance_name} onChange={(e) => setValue({ ...value, instance_name: e.target.value })} />
        </Field>
        <Check checked={value.include_models} onChange={(v) => setValue({ ...value, include_models: v })}>
          {t("backup.general.models")}
        </Check>
        <SaveBar dirty={dirty && Boolean(value.instance_name.trim())} saving={saving} saved={saved} label={t("common.save")} onSave={() => void save()} onDiscard={discard} />
        {error && <p className="error">{error}</p>}
      </div>
    </SettingsCard>
  );
}
