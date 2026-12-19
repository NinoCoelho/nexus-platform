// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// User dialog (wide) — Account · Visible skills · Usage · Actions.
//
// The user→group association lives HERE (UX contract: the association lives in the
// entity dialog); skills and quota ALWAYS belong to the group — the admin does not
// configure any individual knob, only sees them. Saving the group = PUT
// /admin/users/{id} straight from the select.

import { useEffect, useMemo, useState } from "react";
import { errorMessage, fmtCurrency, fmtNumber, useT } from "../../i18n";
import { adminUserQuota, api, putUserGroup, revokeUserSessions } from "../../api";
import type { GroupRow, QuotaSnapshot, UsageRow, UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";

type SkillView = { name: string; enabled: boolean };

/** Current month window (ISO) — slice of /admin/usage in the dialog. */
function monthWindow(): { start: string; end: string } {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), 1);
  const end = new Date(now.getFullYear(), now.getMonth() + 1, 0, 23, 59, 59);
  return { start: start.toISOString(), end: end.toISOString() };
}

export default function UserDialog({
  user,
  groups,
  onClose,
  onChanged,
}: {
  user: UserRow;
  groups: GroupRow[];
  onClose: () => void;
  /** User changed (group/sessions) — the parent revalidates the lists. */
  onChanged: () => void;
}) {
  const { t } = useT();
  const [groupId, setGroupId] = useState(user.group_id ?? "");
  const [savingGroup, setSavingGroup] = useState(false);
  const [skills, setSkills] = useState<SkillView[]>([]);
  const [usage, setUsage] = useState<UsageRow | null>(null);
  const [quota, setQuota] = useState<QuotaSnapshot | null>(null);
  const [confirm, setConfirm] = useState<null | "revoke" | "quota">(null);
  const [error, setError] = useState("");
  const [resetLink, setResetLink] = useState("");

  async function generateResetLink() {
    setError("");
    try {
      const out = await api<{ link: string }>("POST", `/admin/users/${user.id}/password-reset`);
      setResetLink(out.link);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  // Dialog data (visible skills, month usage, remaining quota).
  useEffect(() => {
    let cancelled = false;
    const { start, end } = monthWindow();
    const qs = `user_id=${encodeURIComponent(user.id)}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    Promise.allSettled([
      api<{ skills: SkillView[] }>("GET", `/admin/users/${user.id}/skills`),
      api<{ rows: UsageRow[] }>("GET", `/admin/usage?${qs}`),
      adminUserQuota(user.id),
    ]).then(([sk, us, q]) => {
      if (cancelled) return;
      if (sk.status === "fulfilled") setSkills(sk.value.skills ?? []);
      if (us.status === "fulfilled") setUsage(us.value.rows[0] ?? null);
      if (q.status === "fulfilled") setQuota(q.value);
      if (sk.status === "rejected" && us.status === "rejected" && q.status === "rejected") {
        setError(errorMessage(sk.reason));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [user.id]);

  const remaining = useMemo(() => {
    if (!quota || quota.unlimited) return null;
    const used = (quota.consumed_usd ?? 0) + (quota.reserved_usd ?? 0);
    return Math.max(0, (quota.allowance_usd ?? 0) - used);
  }, [quota]);

  async function changeGroup(next: string) {
    if (!next || next === groupId) return;
    setSavingGroup(true);
    setError("");
    try {
      await putUserGroup(user.id, next);
      setGroupId(next);
      onChanged();
      toast(t("org.userDialog.movedToast"));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSavingGroup(false);
    }
  }

  async function runConfirm() {
    if (!confirm) return;
    setError("");
    try {
      if (confirm === "revoke") {
        const out = await revokeUserSessions(user.id);
        toast(t("org.userDialog.revokedToast", { n: out.revoked }));
      } else {
        await api("POST", `/admin/users/${user.id}/quota-reset`);
        const { start, end } = monthWindow();
        const qs = `user_id=${encodeURIComponent(user.id)}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
        const [q, us] = await Promise.all([
          adminUserQuota(user.id),
          api<{ rows: UsageRow[] }>("GET", `/admin/usage?${qs}`),
        ]);
        setQuota(q);
        setUsage(us.rows[0] ?? null);
        toast(t("org.userDialog.quotaResetToast"));
      }
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <Dialog open title={t("org.userDialog.title", { email: user.email })} onClose={onClose} wide>
      {error && <div className="banner" style={{ marginBottom: "var(--space-3)" }}>{error}</div>}

      {/* ── Conta ────────────────────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>{t("org.userDialog.account")}</h3>
        <p className="settings-help">
          {t("org.userDialog.accountHelp")}
        </p>
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>{t("org.userDialog.email")}</span>
            <input value={user.email} readOnly aria-label={t("org.userDialog.emailAria")} />
          </label>
          <label className="settings-field">
            <span>{t("org.userDialog.role")}</span>
            <input value={user.role} readOnly aria-label={t("org.userDialog.roleAria")} />
          </label>
          <label className="settings-field">
            <span>{t("org.userDialog.group")}</span>
            <select
              value={groupId}
              disabled={savingGroup}
              aria-label={t("org.userDialog.groupAria")}
              onChange={(e) => void changeGroup(e.target.value)}
            >
              {groupId === "" && <option value="">{t("org.userDialog.noGroup")}</option>}
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {/* ── Visible skills (inherited from the group; read-only) ───────────── */}
      <section className="settings-section admin-dsec">
        <h3>{t("org.userDialog.skills")}</h3>
        <p className="settings-help">
          {t("org.userDialog.skillsHelp")}
        </p>
        <div className="cred-list admin-chips">
          {skills.map((sk) => (
            <div key={sk.name} className="cred-item">
              <span className="cred-name">{sk.name}</span>
              {!sk.enabled && <span className="badge warning">{t("org.userDialog.skillOff")}</span>}
            </div>
          ))}
          {skills.length === 0 && <p className="muted">{t("org.userDialog.skillsNone")}</p>}
        </div>
      </section>

      {/* ── Usage (current month) ───────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>{t("org.userDialog.usage")}</h3>
        <p className="settings-help">
          {t("org.userDialog.usageHelp")}
        </p>
        <div className="admin-stats-row">
          <div className="admin-stat">
            <span className="t-label-caps">{t("org.userDialog.calls")}</span>
            <strong className="num">{usage ? usage.calls : "—"}</strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">{t("org.userDialog.tokens")}</span>
            <strong className="num">
              {usage
                ? `${fmtNumber(usage.input_tokens ?? 0)} / ${fmtNumber(usage.output_tokens ?? 0)}`
                : "—"}
            </strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">{t("org.userDialog.cost")}</span>
            <strong className="num">{usage ? fmtCurrency(Number(usage.cost_usd), "USD", 4) : "—"}</strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">{t("org.userDialog.quotaLeft")}</span>
            <strong className="num">
              {quota == null
                ? "—"
                : remaining == null
                  ? t("org.userDialog.unlimited")
                  : fmtCurrency(remaining)}
            </strong>
          </div>
        </div>
      </section>

      {/* ── Actions ────────────────────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>{t("org.userDialog.actions")}</h3>
        <p className="settings-help">
          {t("org.userDialog.actionsHelp")}
        </p>
        <div className="row">
          <Button variant="secondary" onClick={() => setConfirm("revoke")}>
            {t("org.userDialog.revokeActive")}
          </Button>
          <Button variant="secondary" onClick={() => setConfirm("quota")}>
            {t("org.userDialog.resetQuota")}
          </Button>
          <Button variant="secondary" onClick={() => void generateResetLink()}>
            {t("org.userDialog.resetPassword")}
          </Button>
        </div>
        {resetLink && (
          <div style={{ marginTop: "var(--space-3)" }}>
            <strong>{t("org.userDialog.resetLinkTitle")}</strong>
            <p className="settings-help">{t("org.userDialog.resetLinkHelp", { email: user.email })}</p>
            <input className="input" readOnly value={resetLink} onFocus={(e) => e.currentTarget.select()} style={{ width: "100%" }} />
            <Button
              variant="secondary"
              onClick={() => { void navigator.clipboard.writeText(resetLink); toast(t("org.userDialog.linkCopied")); }}
            >
              {t("org.userDialog.copyLink")}
            </Button>
          </div>
        )}
      </section>

      <footer className="settings-footer">
        <Button onClick={onClose}>{t("common.close")}</Button>
      </footer>

      <ConfirmDialog
        open={confirm !== null}
        destructive
        title={confirm === "revoke" ? t("org.userDialog.confirmRevokeTitle") : t("org.userDialog.confirmQuotaTitle")}
        message={
          confirm === "revoke"
            ? t("org.userDialog.confirmRevokeMsg", { email: user.email })
            : t("org.userDialog.confirmQuotaMsg", { email: user.email })
        }
        confirmLabel={confirm === "revoke" ? t("org.common.revoke") : t("org.userDialog.reset")}
        onConfirm={() => void runConfirm()}
        onClose={() => setConfirm(null)}
      />
    </Dialog>
  );
}
