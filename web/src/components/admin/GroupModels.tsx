// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Group dialog > Models. Two independent lists in the group flags:
// `models` restricts the ordinary catalog (empty = all); `personal_models`
// opens models that run on one person's sign-in (empty = none).

import { useEffect, useState } from "react";
import { api } from "../../api";
import { listAdminModels, listAdminProviders } from "../../apiModels";
import { errorMessage, useT } from "../../i18n";
import type { GroupRow } from "../../types";
import { Button } from "../Button";

function readFlags(group: GroupRow): Record<string, unknown> {
  try {
    return JSON.parse(group.flags_json) as Record<string, unknown>;
  } catch {
    return {};
  }
}

const names = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : []);

export default function GroupModels({
  group,
  onSaved,
}: {
  group: GroupRow;
  onSaved: (updated: GroupRow) => void;
}) {
  const { t } = useT();
  const [catalog, setCatalog] = useState<{ ordinary: string[]; personal: string[] } | null>(null);
  const [restricted, setRestricted] = useState(() => names(readFlags(group).models));
  const [granted, setGranted] = useState(() => names(readFlags(group).personal_models));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    Promise.all([listAdminModels(), listAdminProviders()])
      .then(([models, providers]) => {
        if (cancelled) return;
        const claude = new Set(providers.filter((p) => p.kind === "claude_code").map((p) => p.id));
        const isPersonal = (id: string | null | undefined) => claude.has(id ?? "");
        const personal = models.filter((m) => isPersonal(m.provider_id)).map((m) => m.name);
        const ordinary = models.filter((m) => !isPersonal(m.provider_id)).map((m) => m.name);
        // A restriction naming a model that no longer exists stays visible, so it can be cleared.
        const stale = names(readFlags(group).models).filter(
          (n) => !ordinary.includes(n) && !personal.includes(n),
        );
        setCatalog({ ordinary: [...ordinary, ...stale], personal });
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [group.id]);

  async function save() {
    if (!catalog) return;
    setSaving(true);
    setError("");
    try {
      // The flags PATCH replaces the whole object: merge with the existing ones.
      const flags = {
        ...readFlags(group),
        models: restricted.filter((n) => catalog.ordinary.includes(n)),
        personal_models: granted.filter((n) => catalog.personal.includes(n)),
      };
      onSaved(await api<GroupRow>("PATCH", `/admin/groups/${group.id}`, { flags }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  const list = (items: string[], selected: string[], set: (next: string[]) => void) => (
    <div className="cred-list">
      {items.map((name) => (
        <div key={name} className="cred-item">
          <span className="cred-name">{name}</span>
          <label className="admin-skill-toggle">
            <input
              type="checkbox"
              aria-label={name}
              checked={selected.includes(name)}
              onChange={(e) =>
                set(e.target.checked ? [...selected, name] : selected.filter((n) => n !== name))
              }
            />
            {selected.includes(name) && t("org.groupDialog.allowed")}
          </label>
        </div>
      ))}
    </div>
  );

  return (
    <section className="settings-section admin-dsec">
      <h3>{t("org.groupDialog.secModels")}</h3>
      {error && <p className="error">{error}</p>}
      <p className="settings-help">{t("org.groupDialog.modelsHelp")}</p>
      {catalog && (
        <>
          {list(catalog.ordinary, restricted, setRestricted)}
          {catalog.ordinary.length === 0 && <p className="muted">{t("org.groupDialog.noModels")}</p>}
          {restricted.length === 0 && catalog.ordinary.length > 0 && (
            <p className="muted">{t("org.groupDialog.noRestriction")}</p>
          )}
          {catalog.personal.length > 0 && (
            <>
              <h3>{t("org.groupDialog.personalTitle")}</h3>
              <p className="settings-help">{t("org.groupDialog.personalHelp")}</p>
              {list(catalog.personal, granted, setGranted)}
            </>
          )}
          <div className="row" style={{ marginTop: "var(--space-3)" }}>
            <Button variant="primary" loading={saving} onClick={() => void save()}>
              {t("org.groupDialog.saveModels")}
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
