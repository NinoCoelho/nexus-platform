// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Picks who something is shared with: a person (search by name/e-mail), a group (pick from the list)
// or everyone. Replaces typing internal ids by hand.

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useT } from "../../i18n";
import { peopleApi } from "./api";
import { debounce, mapGroups, mapUsers, type DirItem } from "../dashboards/directoryModel";
import type { Subject } from "./model";
import { initials } from "./model";

type Kind = Subject["type"];
const MIN_Q = 3; // non-master users get nothing for shorter prefixes (gateway rule)

export default function PeoplePicker({ value, onChange, exclude = [], allowEveryone = true }: {
  value: Subject | null;
  onChange: (s: Subject | null) => void;
  /** "<type>:<id>" entries that already have access (hidden from the results). */
  exclude?: string[];
  allowEveryone?: boolean;
}) {
  const { t } = useT();
  const [kind, setKind] = useState<Kind>("user");
  const [q, setQ] = useState("");
  const [items, setItems] = useState<DirItem[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState(false);
  const groups = useRef<DirItem[] | null>(null);
  const seq = useRef(0);

  const search = useRef(debounce((query: string) => {
    const my = ++seq.current;
    setBusy(true);
    peopleApi.users(query).then((r) => { if (my === seq.current) { setItems(mapUsers(r)); setDenied(false); } })
      .catch(() => { if (my === seq.current) { setItems([]); setDenied(true); } })
      .finally(() => { if (my === seq.current) setBusy(false); });
  }, 250)).current;
  useEffect(() => () => { search.cancel(); seq.current++; }, [search]);

  const switchKind = (k: Kind) => {
    setKind(k); setQ(""); setItems([]); setOpen(false); setDenied(false);
    onChange(k === "*" ? { type: "*", id: "*", label: "" } : null);
    if (k === "group" && !groups.current) {
      peopleApi.groups().then((r) => { groups.current = mapGroups(r); setItems(groups.current); }).catch(() => setDenied(true));
    } else if (k === "group") setItems(groups.current ?? []);
  };

  const onInput = (v: string) => {
    setQ(v); setOpen(true);
    if (kind === "user") {
      if (v.trim().length >= MIN_Q) search(v.trim());
      else { search.cancel(); seq.current++; setItems([]); setBusy(false); }
    }
  };

  const needle = q.trim().toLowerCase();
  const options = items
    .filter((o) => !exclude.includes(`${kind}:${o.id}`))
    .filter((o) => kind === "user" || !needle || o.label.toLowerCase().includes(needle));

  const pick = (o: DirItem) => {
    onChange({ type: kind as "user" | "group", id: o.id, label: o.sub ? o.sub : o.label });
    setQ(""); setOpen(false);
  };

  const tabs: { k: Kind; label: string }[] = [
    { k: "user", label: t("collab.picker.person") },
    { k: "group", label: t("collab.picker.group") },
    ...(allowEveryone ? [{ k: "*" as Kind, label: t("collab.picker.everyone") }] : []),
  ];
  const hasValue = value !== null && (value.type !== "*" || kind === "*");

  return (
    <div className="co-picker">
      <div className="co-seg" role="group" aria-label={t("collab.picker.label")}>
        {tabs.map((x) => (
          <button key={x.k} type="button" className={kind === x.k ? "on" : ""} aria-pressed={kind === x.k} onClick={() => switchKind(x.k)}>
            {x.label}
          </button>
        ))}
      </div>
      {kind === "*" ? (
        <p className="co-hint">{t("collab.picker.everyoneHint")}</p>
      ) : hasValue && value ? (
        <span className="co-chip">
          <span className="co-avatar" aria-hidden>{initials(value.label)}</span>
          {value.label}
          <button type="button" onClick={() => onChange(null)} aria-label={t("collab.picker.clear")}><X size={12} /></button>
        </span>
      ) : (
        <div className="co-combo" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
          <input
            className="input" value={q} role="combobox" aria-expanded={open} aria-autocomplete="list"
            placeholder={t(kind === "user" ? "collab.picker.searchPerson" : "collab.picker.searchGroup")}
            aria-label={t(kind === "user" ? "collab.picker.searchPerson" : "collab.picker.searchGroup")}
            onFocus={() => setOpen(true)} onChange={(e) => onInput(e.target.value)}
          />
          {open && (
            <ul className="co-options" role="listbox">
              {options.map((o) => (
                <li key={o.id} role="option" aria-selected={false}>
                  <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => pick(o)}>
                    <span className="co-avatar" aria-hidden>{initials(o.sub || o.label)}</span>
                    <span>{o.sub ? o.sub : o.label}</span>
                  </button>
                </li>
              ))}
              {!options.length && (
                <li className="co-hint">
                  {busy ? t("common.loading")
                    : denied ? t("collab.picker.denied")
                    : kind === "user" && needle.length < MIN_Q ? t("collab.picker.typeMore", { n: MIN_Q })
                    : t("collab.picker.none")}
                </li>
              )}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
