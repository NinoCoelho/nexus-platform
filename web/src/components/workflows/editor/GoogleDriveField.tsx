// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { ChevronRight, Folder, HardDrive } from "lucide-react";
import { api, ApiError } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { OPEN_SETTINGS_EVENT } from "../../../settingsEvent";
import { Button } from "../../Button";
import { Combobox } from "../../Popover";
import { Dialog } from "../../ui";

interface Item { id: string; name: string }

/** The user's connected Google accounts (labels only; tokens never leave the gateway). */
function useAccounts(): string[] {
  const [accounts, setAccounts] = useState<string[]>([]);
  useEffect(() => {
    let stop = false;
    api<{ accounts?: { email: string }[] }>("GET", "/google/status")
      .then((r) => { if (!stop) setAccounts((r.accounts ?? []).map((a) => a.email)); }).catch(() => {});
    return () => { stop = true; };
  }, []);
  return accounts;
}

/** Which connected account a trigger watches; empty = any. */
export function GoogleAccountField({ value, label, onChange }: { value: string; label: string; onChange: (v: string | undefined) => void }) {
  const { t } = useT();
  const accounts = useAccounts();
  return <Combobox aria-label={label} value={value} allowCustom onChange={(v) => onChange(v || undefined)}
    options={[{ value: "", label: t("workflows.ed.gdrive.anyAccount") }, ...accounts.map((a) => ({ value: a, label: a }))]} />;
}

/** Drive of a `file.changed` trigger: the id stays editable; the picker fills account, drive and folder. */
export function GoogleDriveField({ value, account, label, onChange, onPick }: {
  value: string; account: string; label: string; onChange: (id: string | undefined) => void;
  onPick: (c: { account: string; drive_id: string; folder?: string }) => void;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  return (
    <>
      <div className="lib-row">
        <input className="input mono" aria-label={label} value={value} onChange={(e) => onChange(e.target.value.trim() || undefined)} />
        <Button size="compact" onClick={() => setOpen(true)}>{t("workflows.ed.lib.choose")}</Button>
      </div>
      {value === "me" && <span className="help">{t("workflows.ed.gdrive.mine")}</span>}
      {open && <DriveDialog initial={account} onClose={() => setOpen(false)} onPick={(c) => { setOpen(false); onPick(c); }} />}
    </>
  );
}

function DriveDialog({ initial, onClose, onPick }: {
  initial: string; onClose: () => void; onPick: (c: { account: string; drive_id: string; folder?: string }) => void;
}) {
  const { t } = useT();
  const accounts = useAccounts();
  const [picked, setPicked] = useState(initial);
  const account = picked || accounts[0] || "";
  const [trail, setTrail] = useState<Item[]>([]); // [drive, folder, folder…]
  const [rows, setRows] = useState<Item[] | null>([]);
  const [truncated, setTruncated] = useState(false);
  const [err, setErr] = useState<{ text: string; connect: boolean } | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!account) return;
    let stop = false;
    setRows(null); setErr(null); setTruncated(false);
    const [drive, ...inside] = trail;
    const q = new URLSearchParams({ account, ...(drive ? { drive_id: drive.id } : {}), ...(inside.length ? { folder_id: inside[inside.length - 1].id } : {}) });
    const load = drive
      ? api<{ folders: Item[]; truncated: boolean }>("GET", `/google/browse/folders?${q}`)
      : api<{ shared_drives: Item[] }>("GET", `/google/browse/drives?${q}`).then((r) => ({ folders: r.shared_drives, truncated: false }));
    load.then((r) => { if (!stop) { setRows(r.folders); setTruncated(r.truncated); } })
      .catch((e) => {
        if (stop) return;
        const code = e instanceof ApiError && e.body && typeof e.body === "object" ? String((e.body as { code?: string }).code ?? "") : "";
        setRows([]); setErr({ text: errorMessage(e), connect: /^google_(account_not_connected|not_connected|scope_not_granted)$/.test(code) });
      });
    return () => { stop = true; };
  }, [account, trail, attempt]);

  const drive = trail[0];
  const folder = trail.slice(1).map((c) => c.name).join("/");
  const enter = (i: Item) => setTrail([...trail, i]);
  return (
    <Dialog open wide title={t("workflows.ed.gdrive.title")} onClose={onClose}
      actions={<><Button onClick={onClose}>{t("workflows.ed.code.cancel")}</Button>
        <Button variant="primary" disabled={!drive || !account} onClick={() => onPick({ account, drive_id: drive.id, folder: folder || undefined })}>
          {folder ? t("workflows.ed.lib.useFolder") : t("workflows.ed.gdrive.useDrive")}</Button></>}>
      <Combobox aria-label={t("workflows.ed.gdrive.account")} value={account} onChange={(v) => { setPicked(v); setTrail([]); }}
        options={[...new Set([...accounts, ...(account ? [account] : [])])].map((a) => ({ value: a, label: a }))} />
      <nav className="lib-trail" aria-label={t("workflows.ed.gdrive.title")}>
        <button type="button" className="link-btn" onClick={() => setTrail([])}>{t("workflows.ed.lib.start")}</button>
        {trail.map((c, i) => (
          <span key={c.id}><ChevronRight size={13} aria-hidden />
            <button type="button" className="link-btn" aria-current={i === trail.length - 1 || undefined} onClick={() => setTrail(trail.slice(0, i + 1))}>{c.name}</button></span>
        ))}
      </nav>
      <ul className="lib-list" aria-busy={rows === null}>
        {!drive && account && (
          <li><button type="button" className="lib-item" onClick={() => enter({ id: "me", name: t("workflows.ed.gdrive.mine") })}>
            <HardDrive size={15} aria-hidden /><span>{t("workflows.ed.gdrive.mine")}</span></button></li>
        )}
        {(rows ?? []).map((r) => (
          <li key={r.id}><button type="button" className="lib-item" onClick={() => enter(r)}>
            {drive ? <Folder size={15} aria-hidden /> : <HardDrive size={15} aria-hidden />}<span>{r.name}</span></button></li>
        ))}
      </ul>
      {rows === null && <p className="help">{t("workflows.ed.lib.loading")}</p>}
      {(err || !account) && (
        <div className="lib-error" role="alert">
          <p className="error-text">{err ? err.text : t("err.google_not_connected")}</p>
          {!err || err.connect
            ? <Button size="compact" onClick={() => { onClose(); window.dispatchEvent(new Event(OPEN_SETTINGS_EVENT)); }}>{t("workflows.ed.lib.connect")}</Button>
            : <Button size="compact" onClick={() => setAttempt((n) => n + 1)}>{t("workflows.ed.lib.retry")}</Button>}
        </div>
      )}
      {drive && rows?.length === 0 && !err && <p className="help">{t("workflows.ed.lib.noFolders")}</p>}
      {truncated && <p className="help">{t("workflows.ed.lib.truncated")}</p>}
    </Dialog>
  );
}
