// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Skills shared at the source: pick one of your skills, say who may use it, see and revoke access.

import { useCallback, useEffect, useState } from "react";
import { Share2, Sparkles, X } from "lucide-react";
import { api } from "../../api";
import { useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import PeoplePicker from "./PeoplePicker";
import {
  granteeName, pendingAccess, sharedPath, shareableSkills, type FolderAccess, type Grantee, type Role, type Subject,
} from "./model";
import { Avatar, Empty, PaneIntro, RoleBadge, type Guard } from "./parts";
import { useConfirm } from "../../hooks/useConfirm";

type MySkill = {
  id: string; name: string; grants: Grantee[]; folders: { name: string; role: Role }[];
};
type SkillsResp = { mine: MySkill[]; shared_with_me: { name: string; owner: string }[] };
type OwnSkill = { name: string; description?: string; trust?: string };

export default function SkillsPane({ guard }: { guard: Guard }) {
  const { t } = useT();
  const [data, setData] = useState<SkillsResp | null>(null);
  const [own, setOwn] = useState<OwnSkill[]>([]);
  const [pick, setPick] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => guard(async () => {
    setData(await api<SkillsResp>("GET", "/api/shared-skills"));
    setOwn((await api<{ skills: OwnSkill[] }>("GET", "/api/skills")).skills ?? []);
  }), [guard]);
  useEffect(() => { void load(); }, [load]);

  if (!data) return <p className="co-hint">{t("common.loading")}</p>;
  const candidates = shareableSkills(own, data.mine);
  const describe = (name: string) => own.find((s) => s.name === name)?.description ?? "";

  const share = () => guard(async () => {
    const r = await api<{ id: string }>("POST", "/api/shared-skills", { name: pick });
    setPick(""); await load(); setOpen(r.id);
  });

  return (
    <div className="co-split co-split-even">
      <section className="co-main">
        <PaneIntro title={t("collab.skills.mine")} text={t("collab.skills.note")} />
        <div className="co-sharebar">
          <select className="co-role co-grow" value={pick} onChange={(e) => setPick(e.target.value)}
            aria-label={t("collab.skills.choose")} disabled={!candidates.length}>
            <option value="">{candidates.length ? t("collab.skills.choose") : t("collab.skills.noneLeft")}</option>
            {candidates.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
          </select>
          <Button variant="primary" size="compact" disabled={!pick} onClick={share}><Share2 size={14} /> {t("collab.skills.share")}</Button>
        </div>
        {!data.mine.length ? (
          <Empty title={t("collab.skills.emptyTitle")} text={t(candidates.length ? "collab.skills.emptyText" : "collab.skills.emptyNoSkills")} />
        ) : (
          <ul className="co-cards">
            {data.mine.map((s) => (
              <SkillCard key={s.id} s={s} description={describe(s.name)} expanded={open === s.id}
                onToggle={() => setOpen(open === s.id ? null : s.id)} guard={guard} reload={load} />
            ))}
          </ul>
        )}
      </section>

      <section className="co-main">
        <PaneIntro title={t("collab.skills.withMe")} text={t("collab.skills.withMeHint")} />
        {!data.shared_with_me.length ? (
          <Empty title={t("collab.skills.noneWithMeTitle")} text={t("collab.skills.noneWithMeText")} />
        ) : (
          <ul className="co-cards">
            {data.shared_with_me.map((s) => (
              <li key={`${s.owner}:${s.name}`} className="co-card">
                <div className="co-card-head">
                  <span className="co-skill-ico" aria-hidden><Sparkles size={16} /></span>
                  <div className="co-grow">
                    <strong>{s.name}</strong>
                    <p className="co-sub">{t("collab.skills.owner", { owner: s.owner })}</p>
                  </div>
                </div>
                <p className="co-hint">{t("collab.skills.useIt", { name: s.name })}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function SkillCard({ s, description, expanded, onToggle, guard, reload }: {
  s: MySkill; description: string; expanded: boolean; onToggle: () => void; guard: Guard; reload: () => Promise<void>;
}) {
  const { t } = useT();
  const [who, setWho] = useState<Subject | null>(null);
  const [fix, setFix] = useState(true);
  const [report, setReport] = useState<FolderAccess[]>([]);
  const everyone = t("collab.picker.everyone");

  const grant = () => who && guard(async () => {
    const r = await api<{ folder_access: FolderAccess[] }>("PUT", `/api/shared-skills/${s.id}/grants`, {
      subject_type: who.type, subject_id: who.id, grant_folders: fix,
    });
    setReport(r.folder_access ?? []); setWho(null); await reload();
  });
  const [confirm, confirmEl] = useConfirm();
  const revoke = async (g: Grantee) => {
    if (!(await confirm({ title: t("collab.skills.revokeTitle"), message: t("collab.skills.revokeConfirm", { name: granteeName(g, everyone), skill: s.name }), confirmLabel: t("collab.skills.revokeTitle") }))) return;
    await guard(async () => {
      await api("DELETE", `/api/shared-skills/${s.id}/grants/${g.subject_type}/${encodeURIComponent(g.subject_id)}`);
      await reload();
    });
  };
  const unshare = async () => {
    if (!(await confirm({ title: t("collab.skills.unshare"), message: t("collab.skills.unshareConfirm", { name: s.name }), confirmLabel: t("collab.skills.unshare") }))) return;
    await guard(async () => { await api("DELETE", `/api/shared-skills/${s.id}`); await reload(); });
  };
  const taken = s.grants.map((g) => `${g.subject_type}:${g.subject_id}`);
  const todo = pendingAccess(report);

  return (
    <li className="co-card">
      {confirmEl}
      <div className="co-card-head">
        <span className="co-skill-ico" aria-hidden><Sparkles size={16} /></span>
        <div className="co-grow">
          <strong>{s.name}</strong>
          {description && <p className="co-sub">{description}</p>}
          <p className="co-sub">
            {s.grants.length ? t("collab.skills.sharedCount", { n: s.grants.length }) : t("collab.skills.notYet")}
          </p>
        </div>
        <Button variant="secondary" size="compact" onClick={onToggle} aria-expanded={expanded}>
          {expanded ? t("common.close") : t("collab.skills.manage")}
        </Button>
      </div>

      {s.grants.length > 0 && (
        <ul className="co-chips">
          {s.grants.map((g) => {
            const label = granteeName(g, everyone);
            return (
              <li key={`${g.subject_type}:${g.subject_id}`} className="co-chip">
                <Avatar label={label} />{label}
                <button type="button" onClick={() => void revoke(g)} aria-label={t("collab.skills.revoke", { name: label })}><X size={12} /></button>
              </li>
            );
          })}
        </ul>
      )}

      {expanded && (
        <div className="co-expand">
          <h4>{t("collab.skills.shareWith")}</h4>
          <PeoplePicker value={who} onChange={setWho} exclude={taken} />
          {s.folders.length > 0 && (
            <div className="co-needs">
              <p className="co-hint">{t("collab.skills.needs")}</p>
              <ul className="co-need-list">
                {s.folders.map((f) => <li key={f.name}>{sharedPath(f.name)} <RoleBadge role={f.role} /></li>)}
              </ul>
              <label className="co-check">
                <input type="checkbox" checked={fix} onChange={(e) => setFix(e.target.checked)} />
                {t("collab.skills.grantFolders")}
              </label>
            </div>
          )}
          <div className="co-row-actions">
            <Button variant="primary" size="compact" disabled={!who} onClick={grant}>{t("collab.skills.shareBtn")}</Button>
            <Button variant="ghost" size="compact" onClick={() => void unshare()}>{t("collab.skills.unshare")}</Button>
          </div>
          {todo.map((r) => (
            <p key={r.folder} className="co-warn">
              {t("collab.skills.access.line", { folder: r.folder, state: t(`collab.skills.access.${r.status}` as I18nKey), users: r.users.join(", ") })}
            </p>
          ))}
        </div>
      )}
    </li>
  );
}
