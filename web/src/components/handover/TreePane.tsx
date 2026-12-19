// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Folder/file tree of the original account with selection checkboxes.
// A ticked folder includes everything under it (children show as "covered").

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, File, Folder } from "lucide-react";
import { useT } from "../../i18n";
import { baseName, fmtBytes, indexTree, selState, type Selection, type TreeEntry } from "./model";

export default function TreePane({
  entries, selection, onToggleFile, onToggleFolder, onPreview,
}: {
  entries: TreeEntry[];
  selection: Selection;
  onToggleFile: (path: string) => void;
  onToggleFolder: (path: string) => void;
  onPreview: (path: string) => void;
}) {
  const { t } = useT();
  const index = useMemo(() => indexTree(entries), [entries]);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());

  function toggleOpen(path: string) {
    const next = new Set(open);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    setOpen(next);
  }

  function render(parent: string, depth: number): React.ReactNode {
    return (index.get(parent) ?? []).map((e) => {
      const isDir = e.type === "dir";
      const st = selState(selection, e.path, e.type);
      const name = baseName(e.path);
      const expanded = isDir && open.has(e.path);
      return (
        <li key={e.path} role="treeitem" aria-expanded={isDir ? expanded : undefined}>
          <div className="ho-row" style={{ paddingLeft: depth * 16 }}>
            {isDir ? (
              <button type="button" className="ho-twisty" aria-label={t("handover.expand", { name })} onClick={() => toggleOpen(e.path)}>
                {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              </button>
            ) : (
              <span className="ho-twisty" />
            )}
            <input
              type="checkbox"
              checked={st !== "off"}
              disabled={st === "covered"}
              title={st === "covered" ? t("handover.includedByFolder") : undefined}
              aria-label={isDir ? t("handover.selectFolder", { name }) : t("handover.selectFile", { name })}
              onChange={() => (isDir ? onToggleFolder(e.path) : onToggleFile(e.path))}
            />
            {isDir ? <Folder size={14} aria-hidden /> : <File size={14} aria-hidden />}
            {isDir ? (
              <button type="button" className="ho-name link" onClick={() => toggleOpen(e.path)}>{name}</button>
            ) : (
              <button type="button" className="ho-name link" title={t("handover.preview")} onClick={() => onPreview(e.path)}>{name}</button>
            )}
            {!isDir && <span className="muted ho-size">{fmtBytes(e.size)}</span>}
          </div>
          {expanded && <ul role="group" className="ho-list">{render(e.path, depth + 1)}</ul>}
        </li>
      );
    });
  }

  if (entries.length === 0) return <p className="muted">{t("handover.treeEmpty")}</p>;
  return <ul role="tree" className="ho-list">{render("", 0)}</ul>;
}
