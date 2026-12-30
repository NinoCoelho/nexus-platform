// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { Laptop, Smartphone, Upload } from "lucide-react";
import { Button } from "../components/Button";
import { Skeleton, toast } from "../components/ui";
import { Tabs } from "../components/Tabs";
import MeetingDetail from "../components/meetings/MeetingDetail";
import Profiles from "../components/meetings/Profiles";
import { meetings, type Meeting, type MeetingSummary } from "../components/meetings/api";
import { durationLabel, groupByDay } from "../components/meetings/model";
import { isStandalone } from "../edition";
import { SatellitePairDialog } from "../components/settings/SatellitePairDialog";
import { LOCALES, useLang, useT } from "../i18n";
import "../styles/meetings.css";

export default function Meetings({ openId, onOpen, onOpenInVault, onOpenInChat }: {
  openId: string | null;
  onOpen: (id: string | null) => void;
  onOpenInVault: (path: string) => void;
  onOpenInChat: (sessionId: string) => void;
}) {
  const { t } = useT();
  const [tab, setTab] = useState("meetings");
  const [open, setOpen] = useState<Meeting | null>(null);

  useEffect(() => {
    if (!openId) { setOpen(null); return; }
    if (open?.id === openId) return;
    let alive = true;
    meetings.read(openId)
      .then((m) => { if (alive) setOpen(m); })
      .catch((e) => { if (alive) { toast((e as Error).message, "error"); onOpen(null); } });
    return () => { alive = false; };
  }, [openId, open?.id, onOpen]);

  if (openId) {
    if (open?.id !== openId) return <div className="mt"><Skeleton style={{ height: 32 }} /><Skeleton style={{ height: 160 }} /></div>;
    return (
      <MeetingDetail
        key={open.id}
        meeting={open}
        onChange={setOpen}
        onBack={() => onOpen(null)}
        onOpenInVault={onOpenInVault}
        onOpenInChat={onOpenInChat}
      />
    );
  }

  return (
    <div className="mt">
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[{ id: "meetings", label: t("meetings.title") }, { id: "profiles", label: t("meetings.profiles.title") }]}
      >
        {tab === "meetings"
          ? <MeetingList onOpen={(m) => { setOpen(m); onOpen(m.id); }} />
          : <Profiles onOpenInVault={onOpenInVault} />}
      </Tabs>
    </div>
  );
}

function MeetingList({ onOpen }: { onOpen: (m: Meeting) => void }) {
  const { t } = useT();
  const lang = useLang();
  const [items, setItems] = useState<MeetingSummary[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [pairing, setPairing] = useState(false);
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
  useEffect(() => { const id = setTimeout(() => void refresh(), query ? 250 : 0); return () => clearTimeout(id); }, [refresh, query]);

  const show = async (id: string) => {
    try { onOpen(await meetings.read(id)); } catch (e) { toast((e as Error).message, "error"); }
  };
  const importFile = async (file: File) => {
    try { onOpen(await meetings.importZip(file)); } catch (e) { toast((e as Error).message, "error"); }
  };

  const filtering = !!(query || tag);
  const empty = loaded && !error && items.length === 0 && !filtering;
  const pick = <input ref={fileRef} type="file" accept=".zip" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void importFile(f); }} />;
  const importButton = <Button size="compact" onClick={() => fileRef.current?.click()}><Upload size={14} /> {t("meetings.import")}</Button>;

  if (!loaded) return <><Skeleton style={{ height: 36 }} /><Skeleton style={{ height: 120 }} /></>;
  if (empty) {
    return (
      <div className="mt-empty">
        {pick}
        <h3>{t("meetings.empty.title")}</h3>
        <p className="mt-note">{t("meetings.empty.lead")}</p>
        <div className="mt-ways">
          <section className="mt-card">
            <Laptop size={18} aria-hidden />
            <span className="mt-name">{t("meetings.empty.mac.title")}</span>
            <span className="mt-summary">{t("meetings.empty.mac.body")}</span>
            {!isStandalone() && <Button size="compact" className="mt-start" onClick={() => setPairing(true)}>{t("meetings.empty.mac.action")}</Button>}
          </section>
          {!isStandalone() && (
            <section className="mt-card">
              <Smartphone size={18} aria-hidden />
              <span className="mt-name">{t("meetings.empty.ios.title")}</span>
              <span className="mt-summary">{t("meetings.empty.ios.body")}</span>
            </section>
          )}
          <section className="mt-card">
            <Upload size={18} aria-hidden />
            <span className="mt-name">{t("meetings.empty.import.title")}</span>
            <span className="mt-summary">{t("meetings.empty.import.body")}</span>
            <span className="mt-start">{importButton}</span>
          </section>
        </div>
        <SatellitePairDialog open={pairing} onClose={() => setPairing(false)} />
      </div>
    );
  }

  const dayLabel = (day: string) => {
    if (!day) return t("meetings.noDate");
    const d = new Date(`${day}T12:00:00`);
    return d.toLocaleDateString(LOCALES[lang], { weekday: "long", day: "numeric", month: "long", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
  };
  const time = (iso: string) => {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString(LOCALES[lang], { hour: "2-digit", minute: "2-digit" });
  };

  return (
    <>
      {pick}
      <div className="mt-filters">
        <input className="input" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("meetings.search")} aria-label={t("meetings.search")} />
        {tags.length > 0 && (
          <select className="input" value={tag} onChange={(e) => setTag(e.target.value)} aria-label={t("meetings.tags")}>
            <option value="">{t("meetings.allTags")}</option>
            {tags.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        )}
        {importButton}
      </div>
      {error && <p className="mt-err" role="alert">{error}</p>}
      {!error && items.length === 0 && <p className="mt-note">{t("meetings.noMatch")}</p>}
      {groupByDay(items).map((group) => (
        <section key={group.day}>
          <h3 className="mt-day">{dayLabel(group.day)}</h3>
          <ul className="mt-list">
            {group.items.map((m) => (
              <li key={m.id}>
                <button type="button" onClick={() => void show(m.id)}>
                  <span className="mt-name">{m.title}</span>
                  {m.tags.map((x) => <span key={x} className="mt-tag">{x}</span>)}
                  <span className="mt-when">{[time(m.started), durationLabel(m.duration_s), m.profile].filter(Boolean).join(" · ")}</span>
                  {m.topic && <span className="mt-meta">{m.topic}</span>}
                  {m.snippet && <span className="mt-snippet">{m.snippet}</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
