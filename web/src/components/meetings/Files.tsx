// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { FileText } from "lucide-react";
import { fetchVaultBlob } from "../../api";
import { Button } from "../Button";
import { useT } from "../../i18n";
import type { Meeting } from "./api";

const IMAGE_RE = /\.(png|jpe?g)$/i;
const fileName = (path: string) => path.slice(path.lastIndexOf("/") + 1);

/** An image in the vault needs the token, so it is fetched and shown from an object URL. */
function Capture({ path, onOpen }: { path: string; onOpen: () => void }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    let alive = true;
    let made = "";
    fetchVaultBlob(path).then((b) => { if (alive) setUrl((made = URL.createObjectURL(b))); }).catch(() => {});
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [path]);
  return (
    <button type="button" className="mt-capture" onClick={onOpen}>
      {url ? <img src={url} alt="" /> : <span className="mt-capture-blank" />}
      <span>{fileName(path)}</span>
    </button>
  );
}

export default function Files({ meeting: m, onOpenInVault }: { meeting: Meeting; onOpenInVault: (path: string) => void }) {
  const { t } = useT();
  const images = m.captures.filter((p) => IMAGE_RE.test(p));
  const documents = [...m.artifacts, ...m.captures.filter((p) => !IMAGE_RE.test(p)).map((path) => ({ path, label: fileName(path) }))];
  return (
    <>
      {images.length + documents.length === 0 && <p className="mt-note">{t("meetings.noFiles")}</p>}
      {documents.length > 0 && (
        <div className="mt-docs">
          {documents.map((a) => <Button key={a.path} size="compact" onClick={() => onOpenInVault(a.path)}><FileText size={14} /> {a.label}</Button>)}
        </div>
      )}
      {images.length > 0 && (
        <div className="mt-captures">
          {images.map((p) => <Capture key={p} path={p} onOpen={() => onOpenInVault(p)} />)}
        </div>
      )}
      <Button size="compact" variant="ghost" className="mt-start" onClick={() => onOpenInVault(`${m.folder}/transcript.md`)}>{t("meetings.openFolder")}</Button>
    </>
  );
}
