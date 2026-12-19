// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Suggest values": queries the public catalog (via gateway) only on click
// and lists up to 5 similar models. Picking one returns the suggestion to the dialog,
// which applies it as a DRAFT — this component never saves anything.

import { useRef, useState } from "react";
import { useT } from "../../i18n";
import { Button } from "../Button";
import { ApiError } from "../../api";
import { suggestModelValues, type SuggestMatch, type SuggestResult } from "../../apiModels";
import { summarizeMatch } from "./modelDraft";

type View =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "result"; res: SuggestResult }
  | { kind: "error"; msg: string };

export function SuggestValues({
  query,
  onApply,
}: {
  query: string;
  onApply: (m: SuggestMatch, res: SuggestResult) => void;
}) {
  const { t } = useT();
  const [view, setView] = useState<View>({ kind: "idle" });
  const [unsupported, setUnsupported] = useState(false);
  const seq = useRef(0);
  const q = query.trim();

  async function run() {
    const my = ++seq.current;
    setView({ kind: "loading" });
    try {
      const res = await suggestModelValues(q, 5);
      if (my !== seq.current) return;
      setView({ kind: "result", res });
    } catch (e) {
      if (my !== seq.current) return;
      if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
        setUnsupported(true);
        setView({ kind: "idle" });
      } else {
        setView({ kind: "error", msg: t("admin.suggest.unavailableLater") });
      }
    }
  }

  const disabledReason = unsupported
    ? t("admin.suggest.unsupported")
    : q === ""
      ? t("admin.suggest.needQuery")
      : "";

  let body: React.ReactNode = null;
  if (view.kind === "loading") body = <p className="model-field-hint">{t("admin.suggest.loading")}</p>;
  else if (view.kind === "error") body = <p className="model-field-hint">{view.msg}</p>;
  else if (view.kind === "result") {
    const { res } = view;
    if (res.error === "disabled") {
      body = <p className="model-field-hint">{t("admin.suggest.disabled")}</p>;
    } else if (res.error && res.matches.length === 0) {
      body = (
        <p className="model-field-hint">
          {res.stale ? t("admin.suggest.unavailableStale") : t("admin.suggest.unavailable")}
        </p>
      );
    } else if (res.matches.length === 0) {
      body = <p className="model-field-hint">{t("admin.suggest.noMatches")}</p>;
    } else {
      body = (
        <>
          {(res.stale || res.error) && (
            <p className="model-field-hint">
              {t("admin.suggest.cached")}
            </p>
          )}
          <ul className="suggest-list">
            {res.matches.map((m) => (
              <li key={`${m.source}:${m.id}`}>
                <button type="button" className="suggest-item" onClick={() => {
                  onApply(m, res);
                  setView({ kind: "idle" });
                }}>
                  <span className="suggest-item-head">
                    <strong>{m.name}</strong>
                    <span className="suggest-item-id">{m.id}</span>
                    <span className="suggest-item-score">{Math.round(m.score * 100)}%</span>
                  </span>
                  <span className="suggest-item-sum">{summarizeMatch(m)}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      );
    }
  }

  return (
    <div className="model-field model-span-2 suggest-box">
      <div className="suggest-bar">
        <Button
          variant="secondary"
          size="compact"
          disabled={unsupported || q === "" || view.kind === "loading"}
          loading={view.kind === "loading"}
          title={disabledReason || undefined}
          onClick={() => void run()}
        >
          {t("admin.suggest.button")}
        </Button>
        <span className="model-field-hint">
          {disabledReason ||
            t("admin.suggest.hint")}
        </span>
        {view.kind === "result" && (
          <button type="button" className="linklike" onClick={() => setView({ kind: "idle" })}>
            {t("common.close")}
          </button>
        )}
      </div>
      {body}
    </div>
  );
}
