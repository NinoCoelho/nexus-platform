// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { useT } from "../../i18n";
import { parseTranscript } from "./model";

export default function Transcript({ text, onOpenInVault }: { text: string; onOpenInVault: (path: string) => void }) {
  const { t } = useT();
  const [query, setQuery] = useState("");
  const lines = parseTranscript(text);
  // two trailing spaces: every utterance stays on its own line
  if (!lines) return <RichMarkdown text={text.replace(/\n/g, "  \n")} onVaultLink={onOpenInVault} />;
  const needle = query.trim().toLowerCase();
  const shown = needle ? lines.filter((l) => `${l.who} ${l.text}`.toLowerCase().includes(needle)) : lines;
  return (
    <>
      <input type="search" className="input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("meetings.searchTranscript")} aria-label={t("meetings.searchTranscript")} />
      {shown.length === 0 && <p className="mt-note">{t("meetings.noMatch")}</p>}
      <ol className="mt-lines">
        {shown.map((l, i) => (
          <li key={i} className={l.note ? "is-note" : ""}>
            <time>{l.at}</time>
            <strong>{l.who}</strong>
            <span>{l.text}</span>
          </li>
        ))}
      </ol>
    </>
  );
}
