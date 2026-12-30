// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { ArrowLeft, MessageSquare, Pencil } from "lucide-react";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";
import { Tabs } from "../Tabs";
import { RichMarkdown } from "../markdown/RichMarkdown";
import DispatchDialog from "../vault/DispatchDialog";
import { formatStamp } from "../dashboards/model";
import { useT } from "../../i18n";
import ActionsDialog from "./ActionsDialog";
import Files from "./Files";
import Menu, { type MenuItem } from "./Menu";
import Transcript from "./Transcript";
import { meetings, type ActionItem, type Meeting } from "./api";
import { durationLabel, parseTags } from "./model";

export default function MeetingDetail({ meeting: m, onChange, onBack, onOpenInVault, onOpenInChat }: {
  meeting: Meeting;
  onChange: (m: Meeting) => void;
  onBack: () => void;
  onOpenInVault: (path: string) => void;
  onOpenInChat: (sessionId: string) => void;
}) {
  const { t } = useT();
  const [tab, setTab] = useState(m.note ? "note" : "transcript");
  const [edit, setEdit] = useState<{ title: string; tags: string } | null>(null);
  const [instructions, setInstructions] = useState<string | null>(null);
  const [items, setItems] = useState<ActionItem[] | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState("");

  const run = async (name: string, fn: () => Promise<void>) => {
    setBusy(name);
    try { await fn(); } catch (e) { toast((e as Error).message, "error"); } finally { setBusy(""); }
  };

  const save = () => run("save", async () => {
    onChange(await meetings.update(m.id, { title: edit!.title, tags: parseTags(edit!.tags) }));
    setEdit(null);
  });
  const redo = () => {
    const text = instructions ?? "";
    setInstructions(null);
    setTab("note");
    void run("redo", async () => { onChange(await meetings.redo(m.id, text)); });
  };
  const download = () => run("export", async () => {
    const url = URL.createObjectURL(await meetings.exportZip(m.id));
    const a = Object.assign(document.createElement("a"), { href: url, download: `meeting-${m.id}.zip` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  });

  const menu: MenuItem[] = [
    { label: t("meetings.redo"), onSelect: () => { if (busy !== "redo") setInstructions(""); } },
    ...(m.can_undo_note ? [{ label: t("meetings.undo"), onSelect: () => void run("undo", async () => onChange(await meetings.undo(m.id))) }] : []),
    { label: t("meetings.export"), onSelect: () => void download() },
    { label: t("meetings.delete"), onSelect: () => setDeleting(true), danger: true },
  ];
  const files = m.artifacts.length + m.captures.length;

  return (
    <div className="mt">
      <Button size="compact" variant="ghost" className="mt-start" onClick={onBack}><ArrowLeft size={14} /> {t("meetings.title")}</Button>
      <header className="mt-head">
        <div className="mt-title">
          <h2>{m.title}</h2>
          <Button size="compact" variant="ghost" aria-label={t("meetings.rename")} title={t("meetings.rename")} onClick={() => setEdit({ title: m.title, tags: m.tags.join(", ") })}><Pencil size={14} /></Button>
        </div>
        <Button size="compact" variant="primary" onClick={() => setAsking(true)}><MessageSquare size={14} /> {t("meetings.chat")}</Button>
        <Menu label={t("meetings.more")} items={menu} />
      </header>
      <p className="mt-meta">
        {[m.started ? formatStamp(m.started) : m.id, durationLabel(m.duration_s), m.profile, m.topic].filter(Boolean).join(" · ")}
        {m.tags.map((x) => <span key={x} className="mt-tag">{x}</span>)}
      </p>
      {busy === "redo" && <p className="mt-banner" role="status">{t("meetings.writing")}</p>}

      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "note", label: t("meetings.report") },
          { id: "actions", label: t("meetings.actions.title") },
          { id: "transcript", label: t("meetings.transcript") },
          { id: "files", label: t("meetings.files"), badge: files || undefined },
        ]}
      >
        {tab === "note" && (m.note
          ? <article className="mt-body"><RichMarkdown text={m.note} onVaultLink={onOpenInVault} /></article>
          : <p className="mt-note">{t("meetings.noReport")}</p>)}
        {tab === "actions" && <>
          {m.actions
            ? <article className="mt-body"><RichMarkdown text={m.actions} onVaultLink={onOpenInVault} /></article>
            : <p className="mt-note">{t("meetings.actions.hint")}</p>}
          <Button size="compact" className="mt-start" loading={busy === "extract"} onClick={() => void run("extract", async () => setItems((await meetings.extract(m.id)).items))}>{t("meetings.actions.find")}</Button>
        </>}
        {tab === "transcript" && <Transcript text={m.transcript} onOpenInVault={onOpenInVault} />}
        {tab === "files" && <Files meeting={m} onOpenInVault={onOpenInVault} />}
      </Tabs>

      <Dialog
        open={!!edit}
        title={t("meetings.rename")}
        onClose={() => setEdit(null)}
        actions={<>
          <Button variant="ghost" onClick={() => setEdit(null)}>{t("meetings.cancel")}</Button>
          <Button variant="primary" loading={busy === "save"} disabled={!edit?.title.trim()} onClick={() => void save()}>{t("meetings.save")}</Button>
        </>}
      >
        <label className="mt-field">
          <span>{t("meetings.name")}</span>
          <input className="input" value={edit?.title ?? ""} onChange={(e) => setEdit((x) => x && { ...x, title: e.target.value })} />
        </label>
        <label className="mt-field">
          <span>{t("meetings.tagsHint")}</span>
          <input className="input" value={edit?.tags ?? ""} onChange={(e) => setEdit((x) => x && { ...x, tags: e.target.value })} />
        </label>
      </Dialog>

      <Dialog
        open={instructions !== null}
        title={t("meetings.redo")}
        onClose={() => setInstructions(null)}
        actions={<>
          <Button variant="ghost" onClick={() => setInstructions(null)}>{t("meetings.cancel")}</Button>
          <Button variant="primary" onClick={redo}>{t("meetings.redo")}</Button>
        </>}
      >
        <label className="mt-field">
          <span>{t("meetings.instructions")}</span>
          <textarea className="input" rows={4} value={instructions ?? ""} onChange={(e) => setInstructions(e.target.value)} />
        </label>
      </Dialog>

      <ActionsDialog meetingId={m.id} items={items} onClose={() => setItems(null)} />
      <DispatchDialog
        open={asking}
        path={`${m.folder}/${m.note ? "note" : "transcript"}.md`}
        onClose={() => setAsking(false)}
        onSent={(sid) => { if (sid) onOpenInChat(sid); else toast(t("meetings.chatSent"), "success"); }}
      />
      <ConfirmDialog
        open={deleting}
        title={t("meetings.delete")}
        message={t("meetings.deleteConfirm", { title: m.title })}
        confirmLabel={t("meetings.delete")}
        destructive
        onClose={() => setDeleting(false)}
        onConfirm={() => void run("delete", async () => { await meetings.remove(m.id); onBack(); })}
      />
    </div>
  );
}
