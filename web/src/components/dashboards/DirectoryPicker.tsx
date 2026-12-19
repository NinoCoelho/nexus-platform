// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { useT } from "../../i18n";
import { DashboardApiError, directoryApi } from "./api";
import {
  DEBOUNCE_MS, MIN_QUERY, canSearch, chipText, debounce, dirErrorKind, mapGroups, mapUsers, mergeLabels,
  moveActive, resolveItem, selectable, serializeIds, toggleId, type DirErrorKind, type DirItem,
} from "./directoryModel";

type Kind = "groups" | "users";

/** Combobox com busca no diretório do gateway (grupos: lista carregada ao abrir; usuários: busca com debounce). */
export default function DirectoryPicker({ kind, label, value, onChange }: {
  kind: Kind; label: string; value: string[]; onChange: (v: string[]) => void;
}) {
  const { t } = useT();
  const uid = useRef(`dp-${Math.random().toString(36).slice(2, 8)}`).current;
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<DirItem[]>([]);
  const [known, setKnown] = useState<Record<string, DirItem>>({});
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<DirErrorKind | null>(null);
  const [active, setActive] = useState(-1);
  const [raw, setRaw] = useState("");
  const [groupsLoaded, setGroupsLoaded] = useState(false);
  const seq = useRef(0);
  const isUsers = kind === "users";

  const load = (query: string) => {
    const my = ++seq.current;
    setLoading(true);
    setErr(null);
    const req = isUsers ? directoryApi.users(query).then(mapUsers) : directoryApi.groups("").then(mapGroups);
    req.then((r) => {
      if (my !== seq.current) return;
      setItems(r);
      setKnown((k) => mergeLabels(k, r));
      if (!isUsers) setGroupsLoaded(true);
    }).catch((e) => {
      if (my !== seq.current) return;
      setItems([]);
      setErr(e instanceof DashboardApiError ? dirErrorKind(e.status) : "other");
    }).finally(() => { if (my === seq.current) setLoading(false); });
  };

  const debounced = useMemo(() => debounce((query: string) => load(query), DEBOUNCE_MS),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []);
  useEffect(() => () => { debounced.cancel(); seq.current++; }, [debounced]);

  // IDs de grupos já salvos: carrega a lista ao montar para mostrar os nomes nos chips
  useEffect(() => { if (!isUsers && value.length > 0) load(""); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []);

  const onOpen = () => {
    setOpen(true);
    if (!isUsers && !groupsLoaded && err !== "forbidden") load("");
  };

  const onInput = (v: string) => {
    setQ(v);
    setOpen(true);
    setActive(-1);
    if (!isUsers) return;
    if (canSearch(v)) debounced(v.trim());
    else { debounced.cancel(); seq.current++; setItems([]); setErr(null); setLoading(false); }
  };

  const needle = q.trim().toLowerCase();
  const options = useMemo(() => {
    const free = selectable(items, value);
    return isUsers || !needle ? free : free.filter((o) => o.label.toLowerCase().includes(needle));
  }, [items, value, isUsers, needle]);

  const pick = (it: DirItem) => {
    setKnown((k) => mergeLabels(k, [it]));
    onChange(serializeIds(toggleId(value, it.id)));
    setQ("");
    setActive(-1);
    setOpen(false);
    if (isUsers) { setItems([]); debounced.cancel(); }
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => moveActive(a, options.length, e.key as "ArrowDown" | "ArrowUp"));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (open && options[active]) pick(options[active]);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      e.stopPropagation(); // não fecha o diálogo junto
      setOpen(false);
    }
  };

  const short = isUsers && !canSearch(q);
  const errKey = err && err !== "short" ? `dashboards.publish.dir.err.${err}` : "";
  const status = loading ? t("dashboards.publish.dir.loading")
    : errKey ? t(errKey as never)
    : short ? t("dashboards.publish.dir.typeMore", { n: MIN_QUERY })
    : options.length === 0 ? t("dashboards.publish.dir.empty") : "";
  const listId = `${uid}-list`;

  return (
    <fieldset className="de-fieldset de-dir">
      <legend>{label}</legend>
      {value.length > 0 && (
        <ul className="de-chips" aria-label={label}>
          {value.map((id) => {
            const it = resolveItem(known, id);
            return (
              <li key={id} className="de-chip" title={id}>
                <span>{chipText(it)}</span>
                <button type="button" onClick={() => onChange(value.filter((x) => x !== id))} aria-label={t("dashboards.picker.remove", { path: it.label })}><X size={11} /></button>
              </li>
            );
          })}
        </ul>
      )}
      <div className="de-combo" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
        <input
          className="input" role="combobox" aria-label={label} aria-expanded={open} aria-controls={listId}
          aria-autocomplete="list" aria-activedescendant={active >= 0 ? `${uid}-o${active}` : undefined}
          value={q} placeholder={t(isUsers ? "dashboards.publish.dir.searchUsers" : "dashboards.publish.dir.searchGroups")}
          onFocus={onOpen} onClick={onOpen} onChange={(e) => onInput(e.target.value)} onKeyDown={onKey}
        />
        {open && err !== "forbidden" && (
          <ul id={listId} className="de-picker-list de-combo-list" role="listbox" aria-label={label}>
            {options.map((o, i) => (
              <li key={o.id} id={`${uid}-o${i}`} role="option" aria-selected={i === active}>
                <button type="button" tabIndex={-1} className={i === active ? "is-on" : ""}
                  onMouseDown={(e) => e.preventDefault()} onClick={() => pick(o)}>
                  {o.label}{o.sub && <small> {o.sub}</small>}
                </button>
              </li>
            ))}
            {status && <li className="de-picker-empty" role={err ? "alert" : "status"}>{status}</li>}
          </ul>
        )}
      </div>
      {err === "forbidden" && (
        <>
          <p className="de-note" role="alert">{t("dashboards.publish.dir.err.forbidden")}</p>
          <details className="de-advanced">
            <summary>{t("dashboards.publish.dir.manual")}</summary>
            <input
              className="input" value={raw} placeholder={t("dashboards.publish.manualId")} aria-label={`${label} (ID)`}
              onChange={(e) => setRaw(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); onChange(serializeIds([...value, raw])); setRaw(""); } }}
            />
          </details>
        </>
      )}
      {err && err !== "forbidden" && !open && <p className="de-err" role="alert">{status}</p>}
    </fieldset>
  );
}
