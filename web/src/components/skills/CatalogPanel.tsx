// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Catálogo de skills (usuário): buscar, clonar (sem credenciais) e atualizar clones.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Copy, RefreshCw } from "lucide-react";

import { useT } from "../../i18n";
import { Button } from "../Button";
import { ConfirmDialog } from "../ui";
import { errText } from "./api";
import { catalogApi, type CatalogItem, type CatalogUpdate } from "./catalogApi";

export function CatalogPanel({ mine, onChanged }: { mine: Set<string>; onChanged: () => void }) {
  const { t } = useT();
  const [items, setItems] = useState<CatalogItem[]>([]);
  const [updates, setUpdates] = useState<CatalogUpdate[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [overwrite, setOverwrite] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const [i, u] = await Promise.all([catalogApi.list(), catalogApi.updates()]);
      setItems(i);
      setUpdates(u);
    } catch (e) {
      setError(errText(e));
    }
  }, []);
  useEffect(() => {
    void reload();
  }, [reload]);

  const updatable = useMemo(() => new Set(updates.map((u) => u.origin_name)), [updates]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((s) => !q || s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q));
  }, [items, query]);

  async function clone(name: string, overwrite: boolean) {
    setError("");
    setNotice("");
    try {
      const r = await catalogApi.clone(name, overwrite);
      setNotice(
        t("skills.catalog.cloned", { name: r.name }) +
          (r.credentials_needed.length ? " " + t("skills.catalog.needs", { keys: r.credentials_needed.join(", ") }) : ""),
      );
      await reload();
      onChanged();
    } catch (e) {
      setError(errText(e));
    }
  }

  return (
    <section className="settings-section">
      <h3>{t("skills.catalog.title")}</h3>
      <p className="muted settings-help">{t("skills.catalog.help")}</p>
      {updates.length > 0 && <p className="sk-muted" role="status">{t("skills.catalog.updates", { n: updates.length })}</p>}
      {error && <div className="banner">{error}</div>}
      {notice && <p className="sk-muted" role="status">{notice}</p>}
      <div className="sk-toolbar">
        <input
          className="input"
          type="search"
          placeholder={t("skills.catalog.search")}
          aria-label={t("skills.catalog.search")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="sk-list">
        {shown.map((sk) => {
          const has = mine.has(sk.name);
          const upd = updatable.has(sk.name);
          return (
            <div key={sk.name} className="sk-item">
              <div className="sk-item-main">
                <span className="sk-item-name">{sk.name}</span>
                <span className="sk-item-desc">{sk.description}</span>
                {sk.requires_keys.length > 0 && (
                  <span className="sk-muted">{t("skills.catalog.keys")}: {sk.requires_keys.join(", ")}</span>
                )}
              </div>
              <span className="sk-chip">{t("skills.catalog.version", { version: sk.version })}</span>
              {sk.tier === "org" && <span className="sk-chip">{t("skills.catalog.org")}</span>}
              {sk.tier !== "org" && upd && (
                <Button
                  size="compact"
                  onClick={() => setOverwrite(sk.name)}
                >
                  <RefreshCw size={13} /> {t("skills.catalog.update")}
                </Button>
              )}
              {sk.tier !== "org" && !has && (
                <Button size="compact" variant="primary" onClick={() => void clone(sk.name, false)}>
                  <Copy size={13} /> {t("skills.catalog.clone")}
                </Button>
              )}
            </div>
          );
        })}
        {shown.length === 0 && <p className="muted">{t("skills.catalog.empty")}</p>}
      </div>
      <ConfirmDialog
        open={overwrite !== null}
        title={t("skills.catalog.update")}
        message={t("skills.catalog.confirmOverwrite")}
        confirmLabel={t("skills.catalog.update")}
        onConfirm={() => {
          const n = overwrite;
          setOverwrite(null);
          if (n) void clone(n, true);
        }}
        onClose={() => setOverwrite(null)}
      />
    </section>
  );
}
