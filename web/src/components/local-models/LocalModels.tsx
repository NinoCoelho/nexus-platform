// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Models that run on this Mac (standalone app): download, use and remove. The list is curated by
// the gateway (server: local_models/); the address of the model process never reaches the browser.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtNumber, hasKey, useT } from "../../i18n";
import type { AnyKey } from "../../i18n/dict";
import { Button } from "../Button";
import { Badge } from "../ui";
import { actions, catalogKey, gigabytes, percent, type Action, type LocalModel, type LocalModelsView } from "./model";
import "../../styles/local-models.css";

const ROOT = "/admin/local-models";
const POLL_MS = 1000;

export default function LocalModels({ onChange }: { onChange?: () => void }) {
  const { t } = useT();
  const [view, setView] = useState<LocalModelsView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [removing, setRemoving] = useState("");
  const known = useRef<string | null>(null);
  const changed = useRef(onChange);
  changed.current = onChange;

  const show = useCallback((next: LocalModelsView) => {
    setView(next);
    const key = catalogKey(next);
    if (known.current !== null && known.current !== key) changed.current?.();
    known.current = key;
  }, []);

  const run = async (id: string, call: () => Promise<LocalModelsView | null>) => {
    setBusy(id);
    setRemoving("");
    try {
      const next = await call();
      if (next) show(next);
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  useEffect(() => {
    void api<LocalModelsView>("GET", ROOT).then(show, (e) => setError(errorMessage(e)));
  }, [show]);

  const downloading = view?.models.some((m) => m.state === "downloading") ?? false;
  useEffect(() => {
    if (!downloading) return;
    // a failed poll is not news: the next one tells
    const timer = setInterval(() => void api<LocalModelsView>("GET", ROOT).then(show, () => {}), POLL_MS);
    return () => clearInterval(timer);
  }, [downloading, show]);

  const act = (m: LocalModel, action: Action) => {
    if (action === "remove") {
      if (removing !== m.id) return setRemoving(m.id);
      return void run(m.id, () => api("DELETE", `${ROOT}/${m.id}`));
    }
    void run(m.id, () => api("POST", `${ROOT}/${m.id}/${action === "resume" ? "download" : action}`));
  };

  const link = () =>
    run("link", async () => {
      const { path } = await api<{ path: string | null }>("POST", `${ROOT}/choose`);
      return path ? api<LocalModelsView>("POST", `${ROOT}/link`, { path }) : null;
    });

  const reason = (code: string) => (hasKey(`err.${code}`) ? t(`err.${code}` as AnyKey) : code);

  return (
    <section className="wide local-models">
      <h2>{t("admin.localModels.title")}</h2>
      <p className="admin-lede">
        {t("admin.localModels.lede")} {view && t("admin.localModels.memory", { gb: view.ram_gb })}
      </p>
      {error && <div className="banner" role="alert">{error}</div>}
      {view?.unavailable && <div className="banner">{reason(view.unavailable)}</div>}
      {!view ? (
        !error && <p className="muted">{t("admin.localModels.loading")}</p>
      ) : (
        <ul>
          {view.models.map((m) => (
            <li key={m.id} className={m.fits ? "" : "unfit"}>
              <div className="local-model-text">
                <strong>{m.label}</strong>{" "}
                {m.in_use && <Badge tone="success">{t("admin.localModels.inUse")}</Badge>}
                {m.recommended && !m.in_use && <Badge tone="accent">{t("admin.localModels.recommended")}</Badge>}
                {m.experimental && <Badge tone="warning">{t("admin.localModels.experimental")}</Badge>}
                {m.linked && <Badge>{t("admin.localModels.linked")}</Badge>}
                {m.loaded && <Badge>{t("admin.localModels.loaded")}</Badge>}
                <Facts m={m} />
                {m.license_note === "commercial_limit" && (
                  <p className="muted">{t("admin.localModels.commercialLimit")}</p>
                )}
                {m.state === "error" && m.error && <p className="error">{reason(m.error)}</p>}
                {m.state === "downloading" && (
                  <div className="local-model-progress">
                    <progress max={100} value={percent(m)} aria-label={m.label} />
                    <span className="muted">
                      {percent(m)}% · {t("admin.localModels.progress", {
                        done: gigabytes(m.downloaded, fmtNumber), total: gigabytes(m.size, fmtNumber),
                      })}
                    </span>
                  </div>
                )}
                {(m.state === "absent" || m.state === "cancelled") && m.downloaded > 0 && (
                  <p className="muted">{t("admin.localModels.paused", { pct: percent(m) })}</p>
                )}
              </div>
              <div className="local-model-actions">
                {m.loaded && (
                  <Button variant="ghost" size="compact" disabled={!!busy} onClick={() => void run(m.id, () => api("POST", `${ROOT}/unload`))}>
                    {t("admin.localModels.unload")}
                  </Button>
                )}
                {actions(m, view).map((a) => (
                  <Button
                    key={a}
                    size="compact"
                    variant={a === "remove" ? (removing === m.id ? "destructive" : "ghost") : a === "cancel" ? "secondary" : "primary"}
                    disabled={!!busy}
                    onClick={() => act(m, a)}
                    onBlur={a === "remove" ? () => setRemoving("") : undefined}
                  >
                    {t(a === "remove" && removing === m.id ? "admin.localModels.removeConfirm" : `admin.localModels.${a}`)}
                  </Button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      )}
      {view && !view.unavailable && (
        <div className="local-model-link">
          <div>
            <strong>{t("admin.localModels.link")}</strong>
            <p className="muted">{t("admin.localModels.linkHelp")}</p>
          </div>
          <Button size="compact" disabled={!!busy} onClick={() => void link()}>{t("admin.localModels.choose")}</Button>
        </div>
      )}
    </section>
  );
}

function Facts({ m }: { m: LocalModel }) {
  const { t } = useT();
  const facts = [
    m.size > 0 && t("admin.localModels.size", { size: gigabytes(m.size, fmtNumber) }),
    t("admin.localModels.needs", { gb: m.min_ram_gb }),
    m.params_b > 0 &&
      (m.active_params_b < m.params_b
        ? t("admin.localModels.active", { active: m.active_params_b, total: m.params_b })
        : t("admin.localModels.params", { total: m.params_b })),
  ].filter(Boolean);
  return (
    <p className="muted">
      {m.linked ? `${m.repo} · ` : ""}
      {facts.join(" · ")}
      {m.license_url && (
        <>
          {" · "}
          <a href={m.license_url} target="_blank" rel="noreferrer">{t("admin.localModels.license", { name: m.license })}</a>
        </>
      )}
    </p>
  );
}
