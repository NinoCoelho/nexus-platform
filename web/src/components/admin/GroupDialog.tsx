// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Group dialog (wide, side nav of sections — SettingsShell pattern):
// General (name/quota/gate) · Members (membership via PUT /admin/users/{id})
// · Skills (allow/deny toggles) · Models (model-phase slot).
//
// Create and edit share the same dialog: "New group" opens with
// `group=null` and, after the POST, the dialog switches to the created group.

import { useEffect, useMemo, useState } from "react";
import { api, putUserGroup } from "../../api";
import { errorMessage, useT, type I18nKey } from "../../i18n";
import type { GroupRow, UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog } from "../ui";

type SkillMap = Record<string, boolean>; // ausente = segue o seed/grants

const SECTIONS = [
  { id: "geral", label: "org.groupDialog.secGeneral" },
  { id: "membros", label: "org.groupDialog.secMembers" },
  { id: "skills", label: "org.groupDialog.secSkills" },
  { id: "modelos", label: "org.groupDialog.secModels" },
  { id: "terminal", label: "org.groupDialog.secTerminal" },
  { id: "socket", label: "org.groupDialog.secSocket" },
  { id: "recursos", label: "org.groupDialog.secFeatures" },
] as const satisfies readonly { id: string; label: I18nKey }[];

type SectionId = (typeof SECTIONS)[number]["id"];

// "*" / "*:*" in the allowlist = any public destination (the checkbox manages this entry)
// "Features" permissions and the default when the flag is absent (mirrors
// the gateway's FEATURE_DEFAULTS: YOLO is opt-in, the rest is enabled).
const FEATURE_KEYS = [
  { key: "can_voice", label: "org.groupDialog.featVoice", def: true },
  { key: "can_yolo_session", label: "org.groupDialog.featYoloSession", def: false },
  { key: "can_yolo_jobs", label: "org.groupDialog.featYoloJobs", def: false },
  { key: "can_extension", label: "org.groupDialog.featExtension", def: true },
  { key: "can_ios", label: "org.groupDialog.featIos", def: true },
  { key: "can_workflows", label: "org.groupDialog.featWorkflows", def: false },
  { key: "can_dashboards", label: "org.groupDialog.featDashboards", def: false },
  { key: "can_desktop", label: "org.groupDialog.featDesktop", def: false },
  { key: "can_m365", label: "org.groupDialog.featM365", def: false },
  { key: "can_google", label: "org.groupDialog.featGoogle", def: false },
  { key: "can_personal_mcp", label: "org.groupDialog.featPersonalMcp", def: false },
] as const satisfies readonly { key: string; label: I18nKey; def: boolean }[];

const featureDefaults = (): Record<string, boolean> =>
  Object.fromEntries(FEATURE_KEYS.map((f) => [f.key, f.def]));

const isAnySocket = (e: string) => ["*", "*:*"].includes(String(e).trim());

export default function GroupDialog({
  group,
  groups,
  users,
  onClose,
  onGroupsChanged,
  onUsersChanged,
}: {
  /** null = create. */
  group: GroupRow | null;
  /** All groups — resolves "default" when removing a member. */
  groups: GroupRow[];
  users: UserRow[];
  onClose: () => void;
  onGroupsChanged: () => void;
  onUsersChanged: () => void;
}) {
  const { t } = useT();
  const [current, setCurrent] = useState<GroupRow | null>(group);
  const [section, setSection] = useState<SectionId>("geral");
  const [form, setForm] = useState({
    name: group?.name ?? "",
    quota: group?.quota_monthly_usd == null ? "" : String(group.quota_monthly_usd),
    gate: String(group?.gate_weekly_pct ?? 25),
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [addIds, setAddIds] = useState<string[]>([]);
  const [removeTarget, setRemoveTarget] = useState<UserRow | null>(null);
  const [skills, setSkills] = useState<SkillMap>({});
  const [universe, setUniverse] = useState<string[]>([]);
  // Server terminal (docs/server-terminal.md): plan flags, merged
  // with the existing ones (the flags PATCH REPLACES the whole object).
  const [term, setTerm] = useState({
    on: false, cpu: "1", mem: "512", timeout: "120", network: false,
    egress: "", jobs: "0", jobTimeout: "3600", disk: "1024",
  });
  const [sock, setSock] = useState({ on: false, all: false, allow: "", timeout: "15", bytes: "65536" });
  const [feat, setFeat] = useState<Record<string, boolean>>(featureDefaults);
  const [termStatus, setTermStatus] = useState<{ enabled: boolean; available: boolean } | null>(null);

  const creating = current === null;

  // Skills universe (deployment seed) + the group's current toggles.
  useEffect(() => {
    if (current === null) return;
    let cancelled = false;
    Promise.allSettled([
      api<{ skills: { name: string }[] }>("GET", "/api/skills"),
      api<SkillMap>("GET", `/admin/groups/${current.id}/skills`),
    ]).then(([uni, sk]) => {
      if (cancelled) return;
      if (uni.status === "fulfilled") setUniverse(uni.value.skills.map((s) => s.name));
      if (sk.status === "fulfilled") setSkills(sk.value);
      if (uni.status === "rejected") setError(errorMessage(uni.reason));
    });
    return () => {
      cancelled = true;
    };
  }, [current?.id]);

  useEffect(() => {
    if (current === null) return;
    try {
      const f = JSON.parse(current.flags_json) as Record<string, unknown>;
      setTerm({
        on: f.can_server_terminal === true,
        cpu: String(f.terminal_cpu ?? "1"),
        mem: String(f.terminal_mem_mb ?? "512"),
        timeout: String(f.terminal_timeout_s ?? "120"),
        network: f.terminal_network === true,
        egress: Array.isArray(f.terminal_egress_allow) ? (f.terminal_egress_allow as string[]).join("\n") : "",
        jobs: String(f.terminal_max_jobs ?? "0"),
        jobTimeout: String(f.terminal_job_timeout_s ?? "3600"),
        disk: String(f.terminal_disk_mb ?? "1024"),
      });
    } catch {
      /* unreadable flags: keep the defaults */
    }
  }, [current?.id, current?.flags_json]);

  useEffect(() => {
    if (current === null) return;
    try {
      const f = JSON.parse(current.flags_json) as Record<string, unknown>;
      setSock({
        on: f.can_server_socket === true,
        all: Array.isArray(f.socket_allow) && (f.socket_allow as string[]).some(isAnySocket),
        allow: Array.isArray(f.socket_allow)
          ? (f.socket_allow as string[]).filter((e) => !isAnySocket(e)).join("\n")
          : "",
        timeout: String(f.socket_timeout_s ?? "15"),
        bytes: String(f.socket_max_bytes ?? "65536"),
      });
    } catch {
      /* unreadable flags: keep the defaults */
    }
  }, [current?.id, current?.flags_json]);

  useEffect(() => {
    if (current === null) return;
    try {
      const f = JSON.parse(current.flags_json) as Record<string, unknown>;
      setFeat(
        Object.fromEntries(
          FEATURE_KEYS.map((x) => [x.key, typeof f[x.key] === "boolean" ? (f[x.key] as boolean) : x.def]),
        ),
      );
    } catch {
      setFeat(featureDefaults());
    }
  }, [current?.id, current?.flags_json]);

  useEffect(() => {
    if (section !== "terminal") return;
    api<{ enabled: boolean; available: boolean }>("GET", "/admin/terminal/status")
      .then(setTermStatus)
      .catch(() => setTermStatus(null));
  }, [section]);

  async function saveTerminal() {
    if (!current) return;
    setSaving(true);
    setError("");
    try {
      let base: Record<string, unknown> = {};
      try {
        base = JSON.parse(current.flags_json) as Record<string, unknown>;
      } catch {
        /* start over from {} */
      }
      const next: Record<string, unknown> = { ...base, can_server_terminal: term.on };
      const num = (v: string) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : undefined);
      for (const [k, v] of [
        ["terminal_cpu", num(term.cpu)],
        ["terminal_mem_mb", num(term.mem)],
        ["terminal_timeout_s", num(term.timeout)],
        ["terminal_max_jobs", num(term.jobs)],
        ["terminal_job_timeout_s", num(term.jobTimeout)],
        ["terminal_disk_mb", num(term.disk)],
      ] as const) {
        if (v !== undefined) next[k] = v;
      }
      next.terminal_network = term.network;
      next.terminal_egress_allow = term.egress.split("\n").map((l) => l.trim()).filter(Boolean);
      const updated = await api<GroupRow>("PATCH", `/admin/groups/${current.id}`, { flags: next });
      setCurrent(updated);
      onGroupsChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function saveFeatures() {
    if (!current) return;
    setSaving(true);
    setError("");
    try {
      let base: Record<string, unknown> = {};
      try {
        base = JSON.parse(current.flags_json) as Record<string, unknown>;
      } catch {
        /* start over from {} */
      }
      const updated = await api<GroupRow>("PATCH", `/admin/groups/${current.id}`, {
        flags: { ...base, ...feat },
      });
      setCurrent(updated);
      onGroupsChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function saveSocket() {
    if (!current) return;
    setSaving(true);
    setError("");
    try {
      let base: Record<string, unknown> = {};
      try {
        base = JSON.parse(current.flags_json) as Record<string, unknown>;
      } catch {
        /* start over from {} */
      }
      const next: Record<string, unknown> = {
        ...base,
        can_server_socket: sock.on,
        socket_allow: [
          ...sock.allow.split("\n").map((l) => l.trim()).filter((l) => l && !isAnySocket(l)),
          ...(sock.all ? ["*"] : []),
        ],
      };
      const num = (v: string) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : undefined);
      const tmo = num(sock.timeout);
      const b = num(sock.bytes);
      if (tmo !== undefined) next.socket_timeout_s = tmo;
      if (b !== undefined) next.socket_max_bytes = b;
      const updated = await api<GroupRow>("PATCH", `/admin/groups/${current.id}`, { flags: next });
      setCurrent(updated);
      onGroupsChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  const members = useMemo(
    () => users.filter((u) => u.group_id === current?.id),
    [users, current?.id],
  );
  const nonMembers = useMemo(
    () => users.filter((u) => u.group_id !== current?.id),
    [users, current?.id],
  );

  /** Creates (POST) or saves (partial PATCH — an absent field is left untouched). */
  async function save() {
    setSaving(true);
    setError("");
    const quota = parseFloat(form.quota);
    const gate = parseFloat(form.gate);
    try {
      if (creating) {
        const created = await api<GroupRow>("POST", "/admin/groups", {
          name: form.name.trim(),
          quota_monthly_usd: Number.isFinite(quota) ? quota : null, // vazio = ilimitado
          gate_weekly_pct: Number.isFinite(gate) ? gate : 25,
        });
        setCurrent(created);
        onGroupsChanged();
        onUsersChanged();
      } else if (current) {
        const updated = await api<GroupRow>("PATCH", `/admin/groups/${current.id}`, {
          name: form.name.trim() || undefined,
          // Partial PATCH: empty = keep (cannot go back to unlimited — API has no explicit null)
          ...(Number.isFinite(quota) ? { quota_monthly_usd: quota } : {}),
          ...(Number.isFinite(gate) ? { gate_weekly_pct: gate } : {}),
        });
        setCurrent(updated);
        onGroupsChanged();
        onUsersChanged();
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function addMembers() {
    if (!current || addIds.length === 0) return;
    setSaving(true);
    setError("");
    try {
      await Promise.all(addIds.map((id) => putUserGroup(id, current.id)));
      setAddIds([]);
      onUsersChanged();
      onGroupsChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function removeMember(u: UserRow) {
    if (!current) return;
    const fallback = groups.find((g) => g.name === "default");
    if (!fallback) {
      setError(t("org.groupDialog.defaultMissing"));
      return;
    }
    setError("");
    try {
      await putUserGroup(u.id, fallback.id); // leaving the group = going to the default (unlimited)
      onUsersChanged();
      onGroupsChanged();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function toggleSkill(name: string, enabled: boolean) {
    if (!current) return;
    setError("");
    try {
      await api("PUT", `/admin/groups/${current.id}/skills/${encodeURIComponent(name)}`, { enabled });
      setSkills((prev) => ({ ...prev, [name]: enabled }));
      onGroupsChanged(); // count for the "enabled skills" column
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const flags = useMemo(() => {
    if (!current) return null;
    try {
      return JSON.parse(current.flags_json) as Record<string, unknown>;
    } catch {
      return null;
    }
  }, [current]);

  return (
    <Dialog
      open
      wide
      title={creating ? t("org.groupDialog.titleNew") : t("org.groupDialog.title", { name: current?.name ?? "" })}
      onClose={onClose}
    >
      {error && <div className="banner" style={{ marginBottom: "var(--space-3)" }}>{error}</div>}

      <div className="settings-body">
        {!creating && (
          <nav className="settings-nav" aria-label={t("org.groupDialog.navAria")}>
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`settings-nav-item ${section === s.id ? "active" : ""}`}
                aria-current={section === s.id}
                onClick={() => setSection(s.id)}
              >
                {t(s.label)}
              </button>
            ))}
          </nav>
        )}

        <div className="settings-content">
          {/* ── Geral ──────────────────────────────────────────────────── */}
          {section === "geral" && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.secGeneral")}</h3>
              <p className="settings-help">
                {creating ? t("org.groupDialog.generalHelpCreate") : t("org.groupDialog.generalHelpEdit")}
              </p>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>{t("org.common.name")}</span>
                  <input
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    placeholder={t("org.groupDialog.namePh")}
                  />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.quotaLabel")}</span>
                  <input
                    value={form.quota}
                    inputMode="decimal"
                    onChange={(e) => setForm({ ...form, quota: e.target.value })}
                    placeholder={creating ? t("org.groupDialog.quotaPhCreate") : "—"}
                  />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.gateLabel")}</span>
                  <input
                    value={form.gate}
                    inputMode="decimal"
                    onChange={(e) => setForm({ ...form, gate: e.target.value })}
                  />
                </label>
              </div>
              {!creating && flags != null && Object.keys(flags).length > 0 && (
                <p className="muted t-caption" style={{ marginTop: "var(--space-2)" }}>
                  flags: <code>{current?.flags_json}</code> {t("org.groupDialog.flagsNote")}
                </p>
              )}
              <div className="row" style={{ justifyContent: "flex-end", marginTop: "var(--space-3)" }}>
                <Button
                  variant="primary"
                  loading={saving}
                  disabled={!form.name.trim()}
                  onClick={() => void save()}
                >
                  {creating ? t("org.groupDialog.createGroup") : t("common.save")}
                </Button>
              </div>
            </section>
          )}

          {/* ── Membros ────────────────────────────────────────────────── */}
          {!creating && section === "membros" && current && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.secMembers")}</h3>
              <p className="settings-help">
                {t("org.groupDialog.membersHelp", { endpoint: "PUT /admin/users/{id}" })}
              </p>
              <div className="cred-list">
                {members.map((u) => (
                  <div key={u.id} className="cred-item">
                    <span className="cred-name">{u.email}</span>
                    <button
                      className="icon-btn danger"
                      title={t("org.groupDialog.removeFromGroup", { email: u.email })}
                      aria-label={t("org.groupDialog.removeFromGroup", { email: u.email })}
                      onClick={() => setRemoveTarget(u)}
                    >
                      ✕
                    </button>
                  </div>
                ))}
                {members.length === 0 && <p className="muted">{t("org.groupDialog.noMembers")}</p>}
              </div>
              {nonMembers.length > 0 && (
                <div className="row" style={{ marginTop: "var(--space-3)" }}>
                  <select
                    multiple
                    size={Math.min(5, nonMembers.length)}
                    aria-label={t("org.groupDialog.nonMembersAria")}
                    value={addIds}
                    onChange={(e) =>
                      setAddIds(Array.from(e.target.selectedOptions).map((o) => o.value))
                    }
                    style={{ flex: 1, height: "auto", minHeight: 64 }}
                  >
                    {nonMembers.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.email}
                        {u.group_name ? ` (${u.group_name})` : ""}
                      </option>
                    ))}
                  </select>
                  <Button
                    variant="primary"
                    loading={saving}
                    disabled={addIds.length === 0}
                    onClick={() => void addMembers()}
                  >
                    {t("org.groupDialog.addN", { n: addIds.length })}
                  </Button>
                </div>
              )}
            </section>
          )}

          {/* ── Skills ─────────────────────────────────────────────────── */}
          {!creating && section === "skills" && current && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.secSkills")}</h3>
              <p className="settings-help">
                {t("org.groupDialog.skillsHelp")}
              </p>
              <div className="cred-list">
                {universe.map((name) => {
                  const enabled = skills[name] !== false;
                  return (
                    <div key={name} className="cred-item">
                      <span className="cred-name">{name}</span>
                      <label className="admin-skill-toggle">
                        <input
                          type="checkbox"
                          checked={enabled}
                          onChange={(e) => void toggleSkill(name, e.target.checked)}
                        />
                        {enabled ? t("org.groupDialog.allowed") : t("org.groupDialog.denied")}
                      </label>
                    </div>
                  );
                })}
                {universe.length === 0 && <p className="muted">{t("org.groupDialog.noSkills")}</p>}
              </div>
            </section>
          )}

          {/* ── Models (model-phase slot) ──────────────────────── */}
          {!creating && section === "modelos" && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.secModels")}</h3>
              <p className="settings-help">
                {t("org.groupDialog.modelsHelp", { flags: "{models: […]}" })}
              </p>
              {flags != null && Array.isArray(flags.models) && flags.models.length > 0 ? (
                <p className="t-caption">
                  {t("org.groupDialog.currentRestriction")} <code>{(flags.models as string[]).join(", ")}</code>
                </p>
              ) : (
                <p className="muted">{t("org.groupDialog.noRestriction")}</p>
              )}
            </section>
          )}
          {/* ── Server terminal ───────────────────────────────────── */}
          {!creating && section === "terminal" && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.termTitle")}</h3>
              <p className="settings-help">
                {t("org.groupDialog.termHelp")}
              </p>
              {termStatus && (
                <p className="t-caption">
                  {t("org.groupDialog.sandboxLabel")}{" "}
                  {!termStatus.enabled
                    ? t("org.groupDialog.sandboxOff")
                    : termStatus.available
                      ? t("org.groupDialog.sandboxReady")
                      : t("org.groupDialog.sandboxUnavailable")}
                </p>
              )}
              <label className="settings-field">
                <span>{t("org.groupDialog.termEnable")}</span>
                <input
                  type="checkbox"
                  checked={term.on}
                  onChange={(e) => setTerm({ ...term, on: e.target.checked })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>{t("org.groupDialog.cpus")}</span>
                  <input value={term.cpu} inputMode="decimal" onChange={(e) => setTerm({ ...term, cpu: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.memory")}</span>
                  <input value={term.mem} inputMode="numeric" onChange={(e) => setTerm({ ...term, mem: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.cmdTimeout")}</span>
                  <input value={term.timeout} inputMode="numeric" onChange={(e) => setTerm({ ...term, timeout: e.target.value })} />
                </label>
              </div>
              <label className="settings-field">
                <span>{t("org.groupDialog.egressLabel")}</span>
                <textarea
                  rows={4}
                  value={term.egress}
                  placeholder={t("org.groupDialog.egressPh")}
                  onChange={(e) => setTerm({ ...term, egress: e.target.value })}
                />
                <span className="t-caption">
                  {t("org.groupDialog.egressHelp1")} <code>{t("org.groupDialog.wildcardDomain")}</code>{" "}
                  {t("org.groupDialog.egressHelp2")} <code>host:*</code> {t("org.groupDialog.egressHelp3")}
                </span>
              </label>
              <label className="settings-field">
                <span>{t("org.groupDialog.fullNetwork")}</span>
                <input
                  type="checkbox"
                  checked={term.network}
                  onChange={(e) => setTerm({ ...term, network: e.target.checked })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>{t("org.groupDialog.bgJobs")}</span>
                  <input value={term.jobs} inputMode="numeric" onChange={(e) => setTerm({ ...term, jobs: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.jobTimeout")}</span>
                  <input value={term.jobTimeout} inputMode="numeric" onChange={(e) => setTerm({ ...term, jobTimeout: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.diskQuota")}</span>
                  <input value={term.disk} inputMode="numeric" onChange={(e) => setTerm({ ...term, disk: e.target.value })} />
                </label>
              </div>
              <Button variant="primary" onClick={() => void saveTerminal()} disabled={saving}>
                {saving ? t("org.groupDialog.saving") : t("org.groupDialog.saveTerminal")}
              </Button>
            </section>
          )}
          {/* ── Server socket ─────────────────────────────────────── */}
          {/* ── Features (voice, YOLO, extension, iOS) ─────────────────────── */}
          {!creating && section === "recursos" && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.featTitle")}</h3>
              <p className="settings-help">{t("org.groupDialog.featHelp")}</p>
              {FEATURE_KEYS.map((f) => (
                <label key={f.key} className="settings-field">
                  <span>{t(f.label)}</span>
                  <input
                    type="checkbox"
                    checked={feat[f.key] ?? f.def}
                    onChange={(e) => setFeat({ ...feat, [f.key]: e.target.checked })}
                  />
                </label>
              ))}
              <Button variant="primary" onClick={() => void saveFeatures()} disabled={saving}>
                {saving ? t("org.groupDialog.saving") : t("org.groupDialog.saveFeatures")}
              </Button>
            </section>
          )}
          {!creating && section === "socket" && (
            <section className="settings-section admin-dsec">
              <h3>{t("org.groupDialog.socketTitle")}</h3>
              <p className="settings-help">
                {t("org.groupDialog.socketHelp")}
              </p>
              <label className="settings-field">
                <span>{t("org.groupDialog.socketEnable")}</span>
                <input
                  type="checkbox"
                  checked={sock.on}
                  onChange={(e) => setSock({ ...sock, on: e.target.checked })}
                />
              </label>
              <label className="settings-field">
                <span>{t("org.groupDialog.socketAll")}</span>
                <input
                  type="checkbox"
                  checked={sock.all}
                  onChange={(e) => setSock({ ...sock, all: e.target.checked })}
                />
                <span className="t-caption">
                  {t("org.groupDialog.socketAllHelp")}
                </span>
              </label>
              <label className="settings-field">
                <span>{t("org.groupDialog.socketAllow")}</span>
                <textarea
                  rows={6}
                  value={sock.allow}
                  placeholder={t("org.groupDialog.socketAllowPh")}
                  onChange={(e) => setSock({ ...sock, allow: e.target.value })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>{t("org.groupDialog.callTimeout")}</span>
                  <input value={sock.timeout} inputMode="numeric" onChange={(e) => setSock({ ...sock, timeout: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.groupDialog.maxBytes")}</span>
                  <input value={sock.bytes} inputMode="numeric" onChange={(e) => setSock({ ...sock, bytes: e.target.value })} />
                </label>
              </div>
              <Button variant="primary" onClick={() => void saveSocket()} disabled={saving}>
                {saving ? t("org.groupDialog.saving") : t("org.groupDialog.saveSocket")}
              </Button>
            </section>
          )}
        </div>
      </div>

      <footer className="settings-footer">
        <Button onClick={onClose}>{t("common.close")}</Button>
      </footer>

      <ConfirmDialog
        open={removeTarget !== null}
        destructive
        title={t("org.groupDialog.removeTitle")}
        message={
          removeTarget
            ? t("org.groupDialog.removeMsg", { email: removeTarget.email })
            : ""
        }
        confirmLabel={t("org.groupDialog.moveToDefault")}
        onConfirm={() => {
          if (removeTarget) void removeMember(removeTarget);
        }}
        onClose={() => setRemoveTarget(null)}
      />
    </Dialog>
  );
}
