// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { fetchVaultBlob } from "../../api";
import { useT } from "../../i18n";
import { highlight, type PreviewKind } from "./highlight";

/** Pré-visualização por tipo. Mídia vem do /vault/raw (exige Bearer) via blob URL. */
export default function FilePreview({
  path, kind, content,
}: { path: string; kind: PreviewKind; content: string }) {
  const { t } = useT();
  const media = kind === "image" || kind === "pdf" || kind === "audio" || kind === "video";
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!media) return;
    let revoked: string | null = null;
    let alive = true;
    setUrl(null);
    setFailed(false);
    fetchVaultBlob(path)
      .then((b) => { if (alive) { revoked = URL.createObjectURL(b); setUrl(revoked); } })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; if (revoked) URL.revokeObjectURL(revoked); };
  }, [path, media]);

  const pretty = useMemo(() => {
    if (kind !== "json") return content;
    try { return JSON.stringify(JSON.parse(content), null, 2); } catch { return content; }
  }, [kind, content]);
  const segs = useMemo(() => (kind === "code" || kind === "json" ? highlight(pretty) : null), [kind, pretty]);

  if (media) {
    if (failed) return <p className="vault-empty-note">{t("vault.preview.failed")}</p>;
    if (!url) return <p className="vault-empty-note">{t("vault.preview.loading")}</p>;
    return (
      <div className={`vault-preview vault-preview-${kind}`}>
        {kind === "image" && <img src={url} alt={path.split("/").pop() ?? path} />}
        {kind === "pdf" && <iframe src={url} title={path} />}
        {kind === "audio" && <audio src={url} controls />}
        {kind === "video" && <video src={url} controls />}
        <a className="link" href={url} download={path.split("/").pop()}>{t("vault.preview.download")}</a>
      </div>
    );
  }
  if (kind === "binary") return <p className="vault-empty-note">{t("vault.preview.binary")}</p>;
  return (
    <div className="vault-preview vault-preview-code">
      <pre className="vault-code" tabIndex={0}>
        <code>
          {segs ? segs.map((s, i) => (s.cls ? <span key={i} className={`hl-${s.cls}`}>{s.text}</span> : s.text)) : pretty}
        </code>
      </pre>
    </div>
  );
}
