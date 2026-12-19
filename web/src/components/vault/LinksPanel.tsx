// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { useT } from "../../i18n";

type Links = { back: string[]; fwd: string[] };
const label = (p: string) => p.replace(/\.md$/i, "");

/** Backlinks (what points to the note) and outgoing links. */
export default function LinksPanel({ path, reloadKey, onOpen }: { path: string; reloadKey: number; onOpen: (p: string) => void }) {
  const { t } = useT();
  const [links, setLinks] = useState<Links | null>(null);

  useEffect(() => {
    let alive = true;
    const q = encodeURIComponent(path);
    Promise.all([
      api<{ backlinks?: string[] }>("GET", `/api/vault/backlinks?path=${q}`),
      api<{ forward_links?: string[] }>("GET", `/api/vault/forward-links?path=${q}`),
    ])
      .then(([b, f]) => { if (alive) setLinks({ back: b.backlinks ?? [], fwd: f.forward_links ?? [] }); })
      .catch(() => { if (alive) setLinks({ back: [], fwd: [] }); });
    return () => { alive = false; };
  }, [path, reloadKey]);

  if (!links || (!links.back.length && !links.fwd.length)) return null;
  const list = (title: string, items: string[]) =>
    items.length > 0 && (
      <div className="vault-links-col">
        <h3>{title} <span>{items.length}</span></h3>
        <ul>
          {items.map((p) => (
            <li key={p}><button className="link" onClick={() => onOpen(p)} title={p}>{label(p)}</button></li>
          ))}
        </ul>
      </div>
    );
  return (
    <aside className="vault-links" aria-label={t("vault.links.aria")}>
      {list(t("vault.links.backlinks"), links.back)}
      {list(t("vault.links.forward"), links.fwd)}
    </aside>
  );
}
