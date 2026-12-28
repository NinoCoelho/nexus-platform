// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Download, MessageSquare, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { api } from "../api";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog, toast } from "../components/ui";
import { RichMarkdown } from "../components/markdown/RichMarkdown";
import DispatchDialog from "../components/vault/DispatchDialog";
import ActionsDialog from "../components/meetings/ActionsDialog";
import { meetings, type ActionItem, type Meeting, type MeetingSummary, type Profile } from "../components/meetings/api";
import { durationLabel, parseTags, profileId } from "../components/meetings/model";
import { formatStamp } from "../components/dashboards/model";
import { useT } from "../i18n";
import "../styles/meetings.css";

const TEMPLATE_PATH = "meetings/report-template.md";

export default function Meetings({ onOpenInVault, onOpenInChat }: {
  onOpenInVault: (path: string) => void;
  onOpenInChat: (sessionId: string) => void;
}) {
  const { t } = useT();
  const [items, setItems] = useState<MeetingSummary[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Meeting | null>(null);
  const [newProfile, setNewProfile] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const request = useRef(0);

  const refresh = useCallback(async () => {
    const n = ++request.current; // a slow earlier search must not overwrite a newer one
    try {
      const r = await meetings.list(query, tag);
      if (n !== request.current) return;
      setItems(r.meetings);
      setTags(r.tags);
      setError("");
    } catch (e) { if (n === request.current) setError((e as Error).message); }
    finally { if (n === request.current) setLoaded(true); }
  }, [query, tag]);
  useEffect(() => { const id = setTimeout(() => void refresh(), 250); return () => clearTimeout(id); }, [refresh]);
  useEffect(() => { meetings.profiles().then(setProfiles).catch(() => setProfiles([])); }, []);

  const show = async (id: string) => {
    try { setOpen(await meetings.read(id)); } catch (e) { toast((e as Error).message, "error"); }
  };

  const importFile = async (file: File) => {
    try { const m = await meetings.importZip(file); setOpen(m); void refresh(); }
    catch (e) { toast((e as Error).message, "error"); }
  };

  const createProfile = async () => {
    const id = profileId(newProfile ?? "");
    if (!id) return;
    const path = `meetings/_profiles/${id}.md`;
    try {
      if (!profiles.some((p) => p.id === id)) {
        await api("PUT", "/api/vault/file", { path, content: `---\nname: ${JSON.stringify(newProfile!.trim())}\n---\n\n${t("meetings.profiles.stub")}\n` });
      }
      setNewProfile(null);
      onOpenInVault(path);
    } catch (e) { toast((e as Error).message, "error"); }
  };

  if (open) {
    return (
      <MeetingDetail
        key={open.id}
        meeting={open}
        onChange={setOpen}
        onBack={() => { setOpen(null); void refresh(); }}
        onOpenInVault={onOpenInVault}
        onOpenInChat={onOpenInChat}
      />
    );
  }

  return (
    <div className="mt">
      <header className="mt-head">
        <h2>{t("meetings.title")}</h2>
        <input ref={fileRef} type="file" accept=".zip" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void importFile(f); }} />
        <Button size="compact" onClick={() => fileRef.current?.click()}><Upload size={14} /> {t("meetings.import")}</Button>
      </header>
      <div className="mt-filters">
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("meetings.search")} aria-label={t("meetings.search")} />
        {tags.length > 0 && (
          <select value={tag} onChange={(e) => setTag(e.target.value)} aria-label={t("meetings.tags")}>
            <option value="">{t("meetings.allTags")}</option>
            {tags.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        )}
      </div>
      {error && <p className="mt-err" role="alert">{error}</p>}
      {loaded && !error && items.length === 0 && <p className="mt-note">{query || tag ? t("meetings.noMatch") : t("meetings.empty")}</p>}
      <ul className="mt-list">
        {items.map((m) => (
          <li key={m.id}>
            <button type="button" onClick={() => void show(m.id)}>
              <span className="mt-name">{m.title}</span>
              {m.tags.map((x) => <span key={x} className="mt-tag">{x}</span>)}
              <span className="mt-meta">
                {[m.started ? formatStamp(m.started) : m.id, durationLabel(m.duration_s), m.profile, m.topic].filter(Boolean).join(" · ")}
              </span>
              {m.snippet && <span className="mt-snippet">{m.snippet}</span>}
            </button>
          </li>
        ))}
      </ul>

      <section className="mt-profiles">
        <header className="mt-head">
          <h3>{t("meetings.profiles.title")}</h3>
          <Button size="compact" onClick={() => setNewProfile("")}><Plus size={14} /> {t("meetings.profiles.new")}</Button>
        </header>
        <p className="mt-note">{t("meetings.profiles.hint")}</p>
        <div className="mt-chips">
          {profiles.map((p) => <Button key={p.id} size="compact" variant="ghost" onClick={() => onOpenInVault(`meetings/_profiles/${p.id}.md`)}>{p.name}</Button>)}
          <Button size="compact" variant="ghost" onClick={() => onOpenInVault(TEMPLATE_PATH)}>{t("meetings.template")}</Button>
        </div>
      </section>

      <Dialog
        open={newProfile !== null}
        title={t("meetings.profiles.new")}
        onClose={() => setNewProfile(null)}
        actions={<>
          <Button variant="ghost" onClick={() => setNewProfile(null)}>{t("meetings.cancel")}</Button>
          <Button variant="primary" disabled={!profileId(newProfile ?? "")} onClick={() => void createProfile()}>{t("meetings.profiles.create")}</Button>
        </>}
      >
        <label className="mt-field">
          <span>{t("meetings.profiles.name")}</span>
          <input autoFocus value={newProfile ?? ""} onChange={(e) => setNewProfile(e.target.value)} />
        </label>
      </Dialog>
    </div>
  );
}

function MeetingDetail({ meeting: m, onChange, onBack, onOpenInVault, onOpenInChat }: {
  meeting: Meeting;
  onChange: (m: Meeting) => void;
  onBack: () => void;
  onOpenInVault: (path: string) => void;
  onOpenInChat: (sessionId: string) => void;
}) {
  const { t } = useT();
  const [tab, setTab] = useState<"note" | "transcript">(m.note ? "note" : "transcript");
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
    void run("redo", async () => { onChange(await meetings.redo(m.id, text)); setTab("note"); });
  };
  const download = () => run("export", async () => {
    const url = URL.createObjectURL(await meetings.exportZip(m.id));
    const a = Object.assign(document.createElement("a"), { href: url, download: `meeting-${m.id}.zip` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  });

  return (
    <div className="mt">
      <header className="mt-head">
        <Button size="compact" variant="ghost" onClick={onBack}><ArrowLeft size={14} /> {t("meetings.back")}</Button>
        <h2>{m.title}</h2>
        <Button size="compact" variant="ghost" onClick={() => setEdit({ title: m.title, tags: m.tags.join(", ") })}><Pencil size={14} /> {t("meetings.rename")}</Button>
        <Button size="compact" variant="ghost" onClick={() => setAsking(true)}><MessageSquare size={14} /> {t("meetings.chat")}</Button>
        <Button size="compact" variant="ghost" loading={busy === "export"} onClick={() => void download()}><Download size={14} /> {t("meetings.export")}</Button>
        <Button size="compact" variant="ghost" onClick={() => setDeleting(true)}><Trash2 size={14} /> {t("meetings.delete")}</Button>
      </header>
      <p className="mt-meta">{[m.started ? formatStamp(m.started) : m.id, durationLabel(m.duration_s), m.profile, ...m.tags].filter(Boolean).join(" · ")}</p>

      <div className="mt-chips">
        <Button size="compact" variant={tab === "note" ? "primary" : "secondary"} onClick={() => setTab("note")}>{t("meetings.report")}</Button>
        <Button size="compact" variant={tab === "transcript" ? "primary" : "secondary"} onClick={() => setTab("transcript")}>{t("meetings.transcript")}</Button>
        <span className="mt-gap" />
        <Button size="compact" loading={busy === "redo"} onClick={() => setInstructions("")}>{t("meetings.redo")}</Button>
        {m.can_undo_note && <Button size="compact" onClick={() => void run("undo", async () => onChange(await meetings.undo(m.id)))}>{t("meetings.undo")}</Button>}
        <Button size="compact" loading={busy === "extract"} onClick={() => void run("extract", async () => setItems((await meetings.extract(m.id)).items))}>{t("meetings.actions.title")}</Button>
      </div>

      {m.artifacts.length > 0 && (
        <div className="mt-chips">
          {m.artifacts.map((a) => <Button key={a.path} size="compact" variant="ghost" onClick={() => onOpenInVault(a.path)}>{a.label}</Button>)}
        </div>
      )}

      <article className="mt-body">
        {tab === "note"
          ? (m.note ? <RichMarkdown text={m.note} onVaultLink={onOpenInVault} /> : <p className="mt-note">{t("meetings.noReport")}</p>)
          // two trailing spaces: every utterance stays on its own line
          : <RichMarkdown text={m.transcript.replace(/\n/g, "  \n")} onVaultLink={onOpenInVault} />}
        {tab === "note" && m.actions && <RichMarkdown text={m.actions} />}
      </article>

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
          <input value={edit?.title ?? ""} onChange={(e) => setEdit((x) => x && { ...x, title: e.target.value })} />
        </label>
        <label className="mt-field">
          <span>{t("meetings.tagsHint")}</span>
          <input value={edit?.tags ?? ""} onChange={(e) => setEdit((x) => x && { ...x, tags: e.target.value })} />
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
          <textarea rows={4} value={instructions ?? ""} onChange={(e) => setInstructions(e.target.value)} />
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
