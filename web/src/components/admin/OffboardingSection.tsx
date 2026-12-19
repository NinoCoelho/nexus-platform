// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Offboarding: offboarded accounts with their handover grants (grant,
// revoke, delete) and the audit log.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDate, hasKey, useT, type I18nKey } from "../../i18n";
import type { UserRow } from "../../types";
import {
  auditLabel, auditQuery, confirmEmailMatches, isActiveGrant, reasonValid, recipientCandidates,
  type AdminGrant, type AuditRow,
} from "../handover/adminModel";
import { Button } from "../Button";
import { Tabs } from "../Tabs";
import { Badge, ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";
import { fmtListDate } from "./UsersSection";

type Account = {
  id: string; email: string; role: string; created_at: string;
  offboarded_at: string | null; offboarded_by: string | null; reason: string; grants: AdminGrant[];
};
type Overview = { accounts: Account[] };

export default function OffboardingSection({
  users, onRefreshUsers,
}: { users: UserRow[]; onRefreshUsers: () => void }) {
  const { t } = useT();
  const [tab, setTab] = useState("accounts");
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [grantFor, setGrantFor] = useState<Account | null>(null);
  const [revoking, setRevoking] = useState<AdminGrant | null>(null);
  const [deleting, setDeleting] = useState<Account | null>(null);

  const refresh = useCallback(async () => {
    setError("");
    try {
      setData(await api<Overview>("GET", "/admin/offboarding"));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function revoke(g: AdminGrant) {
    try {
      await api("DELETE", `/admin/offboarding/grants/${g.id}`);
      toast(t("org.offboard.revokeDone"));
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  return (
    <section className="wide">
      <h2>{t("org.offboard.title")}</h2>
      <p className="settings-help">{t("org.offboard.intro")}</p>
      {error && <div className="banner" role="alert">{error}</div>}
      <Tabs
        label={t("org.offboard.title")}
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "accounts", label: t("org.offboard.tabAccounts") },
          { id: "audit", label: t("org.offboard.tabAudit") },
        ]}
      >
        {tab === "audit" ? (
          <AuditTab users={users} />
        ) : !data ? (
          <div className="admin-loading"><Skeleton style={{ height: 34 }} /><Skeleton style={{ height: 34 }} /></div>
        ) : data.accounts.length === 0 ? (
          <EmptyState message={t("org.offboard.empty")} />
        ) : (
          data.accounts.map((a) => (
            <div key={a.id} className="card" style={{ marginBottom: "var(--space-4)", padding: "var(--space-4)" }}>
              <div className="admin-toolbar">
                <div>
                  <strong>{a.email}</strong>{" "}
                  <Badge tone="warning">{t("org.users.statusOffboarded")}</Badge>
                  <div className="muted">
                    {a.offboarded_at ? t("org.offboard.offboardedOn", { date: fmtListDate(a.offboarded_at) }) : ""}
                    {a.reason ? ` · ${t("org.offboard.reasonLine", { reason: a.reason })}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "var(--space-2)" }}>
                  <Button size="compact" variant="primary" onClick={() => setGrantFor(a)}>{t("org.offboard.grantBtn")}</Button>
                  <Button size="compact" variant="destructive" onClick={() => setDeleting(a)}>{t("org.offboard.deleteBtn")}</Button>
                </div>
              </div>
              <h3 className="admin-h2-sub">{t("org.offboard.grantsTitle")}</h3>
              {a.grants.length === 0 ? (
                <p className="muted">{t("org.offboard.noGrants")}</p>
              ) : (
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t("org.offboard.colRecipient")}</th>
                      <th>{t("org.offboard.colScope")}</th>
                      <th>{t("org.offboard.colReason")}</th>
                      <th>{t("org.offboard.colGranted")}</th>
                      <th aria-label={t("org.common.actions")} />
                    </tr>
                  </thead>
                  <tbody>
                    {a.grants.map((g) => (
                      <tr key={g.id}>
                        <td>{g.recipient_email || g.recipient_user_id}</td>
                        <td>{g.include_history ? t("org.offboard.scopeHistory") : t("org.offboard.scopeFiles")}</td>
                        <td className="muted">{g.reason}</td>
                        <td className="muted">{fmtListDate(g.created_at)}</td>
                        <td>
                          {isActiveGrant(g) ? (
                            <Button size="compact" variant="ghost" onClick={() => setRevoking(g)}>{t("org.offboard.revokeBtn")}</Button>
                          ) : (
                            <span className="muted">{t("org.offboard.revokedOn", { date: fmtListDate(g.revoked_at) })}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ))
        )}
      </Tabs>

      <GrantDialog
        account={grantFor}
        users={users}
        onClose={() => setGrantFor(null)}
        onDone={() => void refresh()}
      />
      <ConfirmDialog
        open={revoking !== null}
        title={t("org.offboard.revokeTitle", { email: revoking?.recipient_email ?? "" })}
        message={t("org.offboard.revokeBody")}
        confirmLabel={t("org.offboard.revokeBtn")}
        destructive
        onConfirm={() => revoking && void revoke(revoking)}
        onClose={() => setRevoking(null)}
      />
      <DeleteDialog
        account={deleting}
        onClose={() => setDeleting(null)}
        onDone={() => { void refresh(); onRefreshUsers(); }}
      />
    </section>
  );
}

function GrantDialog({
  account, users, onClose, onDone,
}: { account: Account | null; users: UserRow[]; onClose: () => void; onDone: () => void }) {
  const { t } = useT();
  const [recipient, setRecipient] = useState("");
  const [reason, setReason] = useState("");
  const [history, setHistory] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const candidates = account ? recipientCandidates(users, account.id, account.grants) : [];

  function close() {
    setRecipient(""); setReason(""); setHistory(false); setError("");
    onClose();
  }
  async function submit() {
    if (!account) return;
    setBusy(true);
    setError("");
    try {
      await api("POST", `/admin/offboarding/users/${account.id}/grants`, {
        recipient_user_id: recipient, reason: reason.trim(), include_history: history,
      });
      toast(t("org.offboard.grantDone"));
      onDone();
      close();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={account !== null}
      title={t("org.offboard.grantTitle", { email: account?.email ?? "" })}
      onClose={close}
      actions={
        <>
          <Button variant="ghost" onClick={close}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={busy} disabled={!recipient || !reasonValid(reason)} onClick={() => void submit()}>
            {t("org.offboard.grantConfirm")}
          </Button>
        </>
      }
    >
      <p className="settings-help">{t("org.offboard.grantHelp")}</p>
      {candidates.length === 0 ? (
        <p className="muted">{t("org.offboard.noCandidates")}</p>
      ) : (
        <label className="settings-field">
          <span>{t("org.offboard.recipientLabel")}</span>
          <select value={recipient} onChange={(e) => setRecipient(e.target.value)}>
            <option value="">{t("org.offboard.recipientPh")}</option>
            {candidates.map((u) => <option key={u.id} value={u.id}>{u.email}</option>)}
          </select>
        </label>
      )}
      <label className="settings-field" style={{ marginTop: "var(--space-3)" }}>
        <span>{t("org.offboard.reasonLabel")}</span>
        <textarea rows={2} value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} />
      </label>
      <label style={{ display: "flex", gap: "var(--space-2)", alignItems: "center", marginTop: "var(--space-3)" }}>
        <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />
        <span>{t("org.offboard.includeHistory")}</span>
      </label>
      {history && <div className="banner" role="note" style={{ marginTop: "var(--space-2)" }}>{t("org.offboard.historyWarn")}</div>}
      {error && <div className="banner" role="alert" style={{ marginTop: "var(--space-3)" }}>{error}</div>}
    </Dialog>
  );
}

function DeleteDialog({
  account, onClose, onDone,
}: { account: Account | null; onClose: () => void; onDone: () => void }) {
  const { t } = useT();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function close() { setTyped(""); setError(""); onClose(); }
  async function submit() {
    if (!account) return;
    setBusy(true);
    setError("");
    try {
      await api("DELETE", `/admin/offboarding/users/${account.id}`, { confirm_email: typed.trim() });
      toast(t("org.offboard.deleteDone"));
      onDone();
      close();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={account !== null}
      title={t("org.offboard.deleteTitle", { email: account?.email ?? "" })}
      onClose={close}
      actions={
        <>
          <Button variant="ghost" onClick={close}>{t("common.cancel")}</Button>
          <Button
            variant="destructive"
            loading={busy}
            disabled={!account || !confirmEmailMatches(typed, account.email)}
            onClick={() => void submit()}
          >
            {t("org.offboard.deleteConfirm")}
          </Button>
        </>
      }
    >
      <div className="banner" role="alert">{t("org.offboard.deleteBody")}</div>
      <label className="settings-field" style={{ marginTop: "var(--space-3)" }}>
        <span>{t("org.offboard.deleteType", { email: account?.email ?? "" })}</span>
        <input value={typed} autoComplete="off" onChange={(e) => setTyped(e.target.value)} />
      </label>
      {error && <div className="banner" role="alert" style={{ marginTop: "var(--space-3)" }}>{error}</div>}
    </Dialog>
  );
}

const AUDIT_PAGE = 100;

function AuditTab({ users }: { users: UserRow[] }) {
  const { t } = useT();
  const [userId, setUserId] = useState("");
  const [showBrowse, setShowBrowse] = useState(false);
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let off = false;
    setRows(null);
    setError("");
    api<{ items: AuditRow[] }>("GET", `/admin/offboarding/audit?${auditQuery(userId, AUDIT_PAGE, { showBrowse })}`).then(
      (r) => { if (!off) { setRows(r.items); setMore(r.items.length >= AUDIT_PAGE); } },
      (e) => { if (!off) { setError(errorMessage(e)); setRows([]); setMore(false); } },
    );
    return () => { off = true; };
  }, [userId, showBrowse]);

  async function loadMore() {
    if (!rows || rows.length === 0) return;
    try {
      const r = await api<{ items: AuditRow[] }>(
        "GET", `/admin/offboarding/audit?${auditQuery(userId, AUDIT_PAGE, { showBrowse, beforeId: rows[rows.length - 1].id })}`);
      setRows([...rows, ...r.items]);
      setMore(r.items.length >= AUDIT_PAGE);
    } catch (e) { setError(errorMessage(e)); }
  }

  return (
    <>
      <p className="settings-help">{t("org.offboard.auditNote")}</p>
      <div className="admin-toolbar">
        <label className="settings-field">
          <span>{t("org.offboard.auditFilter")}</span>
          <select value={userId} onChange={(e) => setUserId(e.target.value)}>
            <option value="">{t("org.offboard.auditAll")}</option>
            {users.map((u) => <option key={u.id} value={u.id}>{u.email}</option>)}
          </select>
        </label>
        <label className="settings-field" style={{ flexDirection: "row", alignItems: "center", gap: "var(--space-2)" }}>
          <input type="checkbox" checked={showBrowse} onChange={(e) => setShowBrowse(e.target.checked)} />
          <span>{t("org.offboard.auditShowBrowse")}</span>
        </label>
      </div>
      {error && <div className="banner" role="alert">{error}</div>}
      {rows === null ? (
        <Skeleton style={{ height: 34 }} />
      ) : rows.length === 0 ? (
        <EmptyState message={t("org.offboard.auditEmpty")} />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("org.offboard.colWhen")}</th>
              <th>{t("org.offboard.colAction")}</th>
              <th>{t("org.offboard.colActor")}</th>
              <th>{t("org.offboard.colAccount")}</th>
              <th>{t("org.offboard.colRecipient")}</th>
              <th>{t("org.offboard.colReason")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="muted">{fmtDate(r.ts, { dateStyle: "short", timeStyle: "short" })}</td>
                <td>{hasKey(`org.offboard.act.${r.action}`) ? t(`org.offboard.act.${r.action}` as I18nKey) : r.action}</td>
                <td>{auditLabel(r.actor, users, r)}</td>
                <td>{auditLabel(r.target_user, users, r)}</td>
                <td>{r.recipient ? auditLabel(r.recipient, users, r) : "—"}</td>
                <td className="muted">{r.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {more && rows && rows.length > 0 && (
        <div style={{ marginTop: "var(--space-3)" }}>
          <Button size="compact" onClick={() => void loadMore()}>{t("org.offboard.auditMore")}</Button>
        </div>
      )}
    </>
  );
}
