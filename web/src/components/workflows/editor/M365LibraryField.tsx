// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ChevronRight, Cloud, Folder, Globe, Library } from "lucide-react";
import { api, ApiError } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { OPEN_SETTINGS_EVENT } from "../../../settingsEvent";
import { Button } from "../../Button";
import { Dialog } from "../../ui";

export interface LibraryChoice { drive_id: string; folder?: string }
interface Crumb { kind: "site" | "drive" | "folder"; id: string; name: string }
interface Failure { text: string; ref: string; connect: boolean }
interface Row { kind: Crumb["kind"]; id: string; name: string; hint?: string }

const browse = <T,>(what: string, q: Record<string, string>) => api<T>("GET", `/m365/browse/${what}?${new URLSearchParams(q)}`);

function failure(e: unknown): Failure {
  const body = (e instanceof ApiError && e.body && typeof e.body === "object" ? e.body : {}) as { code?: string; params?: { request_id?: string } };
  return { text: errorMessage(e), ref: body.params?.request_id ?? "", connect: body.code === "m365_not_connected" };
}

const ICON = { site: Globe, drive: Library, folder: Folder };

async function load(trail: Crumb[], q: string): Promise<{ rows: Row[]; truncated: boolean }> {
  const last = trail[trail.length - 1];
  if (!last) {
    const r = await browse<{ sites: { site_id: string; name: string | null; link?: string }[] }>("sites", { q });
    return { rows: r.sites.map((s) => ({ kind: "site", id: s.site_id, name: s.name || s.link || s.site_id, hint: s.link })), truncated: false };
  }
  if (last.kind === "site") {
    const r = await browse<{ drives: { drive_id: string; name: string }[] }>("drives", { site_id: last.id });
    return { rows: r.drives.map((d) => ({ kind: "drive", id: d.drive_id, name: d.name })), truncated: false };
  }
  const drive = trail.find((c) => c.kind === "drive")!;
  const r = await browse<{ folders: { item_id: string; name: string }[]; truncated: boolean }>("folders",
    { drive_id: drive.id, ...(last.kind === "folder" ? { item_id: last.id } : {}) });
  return { rows: r.folders.map((f) => ({ kind: "folder", id: f.item_id, name: f.name })), truncated: r.truncated };
}

/** Library of a `file.changed` trigger: the id stays editable; the picker fills library and folder. */
export function M365LibraryField({ value, label, onChange, onPick }: {
  value: string; label: string; onChange: (id: string | undefined) => void; onPick: (c: LibraryChoice) => void;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  useEffect(() => { // ids are unreadable: show the library's name (best effort)
    setName("");
    if (!value || value === "me") return;
    let stop = false;
    const h = setTimeout(() => browse<{ name?: string }>("drive", { drive_id: value }).then((r) => { if (!stop) setName(r.name ?? ""); }).catch(() => {}), 400);
    return () => { stop = true; clearTimeout(h); };
  }, [value]);
  return (
    <>
      <div className="lib-row">
        <input className="input mono" aria-label={label} value={value} onChange={(e) => onChange(e.target.value.trim() || undefined)} />
        <Button size="compact" onClick={() => setOpen(true)}>{t("workflows.ed.lib.choose")}</Button>
      </div>
      {(value === "me" || name) && <span className="help">{value === "me" ? t("workflows.ed.lib.onedrive") : name}</span>}
      {open && <LibraryDialog onClose={() => setOpen(false)} onPick={(c) => { setOpen(false); onPick(c); }} />}
    </>
  );
}

function LibraryDialog({ onClose, onPick }: { onClose: () => void; onPick: (c: LibraryChoice) => void }) {
  const { t } = useT();
  const [trail, setTrail] = useState<Crumb[]>([]);
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Row[] | null>([]);
  const [truncated, setTruncated] = useState(false);
  const [err, setErr] = useState<Failure | null>(null);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  useEffect(() => {
    let stop = false;
    setRows(null); setErr(null); setTruncated(false);
    load(trail, q).then((r) => { if (!stop) { setRows(r.rows); setTruncated(r.truncated); } })
      .catch((e) => { if (!stop) { setRows([]); setErr(failure(e)); } });
    return () => { stop = true; };
  }, [trail, q, attempt]);

  const drive = trail.find((c) => c.kind === "drive");
  const folder = trail.filter((c) => c.kind === "folder").map((c) => c.name).join("/");
  const enter = (c: Crumb) => setTrail([...trail, c]);
  const search = (e: FormEvent) => { e.preventDefault(); if (text.trim() === q) retry(); else setQ(text.trim()); };

  return (
    <Dialog open wide title={t("workflows.ed.lib.title")} onClose={onClose}
      actions={<><Button onClick={onClose}>{t("workflows.ed.code.cancel")}</Button>
        <Button variant="primary" disabled={!drive} onClick={() => drive && onPick({ drive_id: drive.id, folder: folder || undefined })}>
          {folder ? t("workflows.ed.lib.useFolder") : t("workflows.ed.lib.useLibrary")}</Button></>}>
      <nav className="lib-trail" aria-label={t("workflows.ed.lib.title")}>
        <button type="button" className="link-btn" onClick={() => setTrail([])}>{t("workflows.ed.lib.start")}</button>
        {trail.map((c, i) => (
          <span key={c.id}><ChevronRight size={13} aria-hidden />
            <button type="button" className="link-btn" aria-current={i === trail.length - 1 || undefined} onClick={() => setTrail(trail.slice(0, i + 1))}>{c.name}</button></span>
        ))}
      </nav>
      {!trail.length && (
        <form className="lib-row" onSubmit={search}>
          <input autoFocus className="input" value={text} aria-label={t("workflows.ed.lib.search")} placeholder={t("workflows.ed.lib.search")} onChange={(e) => setText(e.target.value)} />
          <Button type="submit" size="compact" disabled={!text.trim() && !q}>{t("workflows.ed.lib.searchBtn")}</Button>
        </form>
      )}
      <ul className="lib-list" aria-busy={rows === null}>
        {!trail.length && (
          <li><button type="button" className="lib-item" onClick={() => enter({ kind: "drive", id: "me", name: t("workflows.ed.lib.onedrive") })}>
            <Cloud size={15} aria-hidden /><span>{t("workflows.ed.lib.onedrive")}</span></button></li>
        )}
        {(rows ?? []).map((r) => {
          const I = ICON[r.kind];
          return (
            <li key={r.id}><button type="button" className="lib-item" onClick={() => enter({ kind: r.kind, id: r.id, name: r.name })}>
              <I size={15} aria-hidden /><span>{r.name}</span>{r.hint && <small>{r.hint}</small>}</button></li>
          );
        })}
      </ul>
      {rows === null && <p className="help">{t("workflows.ed.lib.loading")}</p>}
      {err && (
        <div className="lib-error" role="alert">
          <p className="error-text">{err.text}{err.ref && <small>{t("workflows.ed.lib.ref", { id: err.ref })}</small>}</p>
          {err.connect
            ? <Button size="compact" onClick={() => { onClose(); window.dispatchEvent(new Event(OPEN_SETTINGS_EVENT)); }}>{t("workflows.ed.lib.connect")}</Button>
            : <Button size="compact" onClick={retry}>{t("workflows.ed.lib.retry")}</Button>}
        </div>
      )}
      {rows?.length === 0 && !err && <p className="help">{t(drive ? "workflows.ed.lib.noFolders" : trail.length || q ? "workflows.ed.lib.none" : "workflows.ed.lib.noSites")}</p>}
      {truncated && <p className="help">{t("workflows.ed.lib.truncated")}</p>}
    </Dialog>
  );
}
