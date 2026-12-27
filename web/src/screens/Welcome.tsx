// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import ModelsSection from "../components/admin/ModelsSection";
import ProvidersSection from "../components/admin/ProvidersSection";
import LocalModels from "../components/local-models/LocalModels";
import { Button } from "../components/Button";
import { isStandalone } from "../edition";
import "../styles/welcome.css";
import { LANGS, LANG_LABELS, setLangPreference, useLang, useT, type Lang } from "../i18n";

const DONE_KEY = "nxp-welcome-done";
const LICENSE_URL = "https://github.com/NinoCoelho/nexus-platform/blob/main/LICENSE";

/** First run of the standalone Mac app. */
export const welcomePending = (): boolean => isStandalone() && localStorage.getItem(DONE_KEY) !== "1";

export default function Welcome({ onDone, onRestore }: { onDone: () => void; onRestore: () => void }) {
  const { t } = useT();
  const lang = useLang();
  const [accepted, setAccepted] = useState(false);
  const [catalog, setCatalog] = useState(0); // local models change the lists below
  const leave = (next: () => void) => { localStorage.setItem(DONE_KEY, "1"); next(); };
  return (
    <div className="welcome">
      <header>
        <h1>{t("shell.welcome.title")}</h1>
        <p className="muted">{t("shell.welcome.lede")}</p>
        <label>
          {t("shell.welcome.language")}{" "}
          <select className="input" value={lang} onChange={(e) => setLangPreference(e.target.value as Lang)}>
            {LANGS.map((l) => <option key={l} value={l}>{LANG_LABELS[l]}</option>)}
          </select>
        </label>
      </header>
      <section>
        <h2>{t("shell.welcome.model")}</h2>
        <p className="muted">{t("shell.welcome.modelHelp")}</p>
        <LocalModels onChange={() => setCatalog((n) => n + 1)} />
        <ProvidersSection key={`p${catalog}`} />
        <ModelsSection key={`m${catalog}`} />
      </section>
      <footer>
        <label>
          <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />{" "}
          {t("shell.welcome.accept")}{" "}
          <a href={LICENSE_URL} target="_blank" rel="noreferrer">{t("shell.welcome.license")}</a>
        </label>
        <Button variant="ghost" disabled={!accepted} onClick={() => leave(onRestore)}>{t("shell.welcome.restore")}</Button>
        <Button variant="primary" disabled={!accepted} onClick={() => leave(onDone)}>{t("shell.welcome.start")}</Button>
      </footer>
    </div>
  );
}
