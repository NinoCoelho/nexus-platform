// Diálogo do grupo (wide, nav lateral de seções — padrão SettingsShell):
// Geral (nome/quota/gate) · Membros (associação via PUT /admin/users/{id})
// · Skills (toggles allow/deny) · Modelos (slot da fase de modelos).
//
// Criação e edição compartilham o mesmo diálogo: "Novo grupo" abre com
// `group=null` e, após o POST, o diálogo migra para o grupo criado.

import { useEffect, useMemo, useState } from "react";
import { api, putUserGroup } from "../../api";
import type { GroupRow, UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog } from "../ui";

type SkillMap = Record<string, boolean>; // ausente = segue o seed/grants

const SECTIONS = [
  { id: "geral", label: "Geral" },
  { id: "membros", label: "Membros" },
  { id: "skills", label: "Skills" },
  { id: "modelos", label: "Modelos" },
  { id: "terminal", label: "Terminal" },
  { id: "socket", label: "Socket" },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

// "*" / "*:*" na allowlist = qualquer destino público (o checkbox gerencia essa entrada)
const isAnySocket = (e: string) => ["*", "*:*"].includes(String(e).trim());

export default function GroupDialog({
  group,
  groups,
  users,
  onClose,
  onGroupsChanged,
  onUsersChanged,
}: {
  /** null = criação. */
  group: GroupRow | null;
  /** Todos os grupos — resolve o "default" ao remover membro. */
  groups: GroupRow[];
  users: UserRow[];
  onClose: () => void;
  onGroupsChanged: () => void;
  onUsersChanged: () => void;
}) {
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
  // Terminal no servidor (docs/server-terminal.md): flags do plano, mescladas
  // com as existentes (o PATCH de flags SUBSTITUI o objeto inteiro).
  const [term, setTerm] = useState({
    on: false, cpu: "1", mem: "512", timeout: "120", network: false,
    egress: "", jobs: "0", jobTimeout: "3600", disk: "1024",
  });
  const [sock, setSock] = useState({ on: false, all: false, allow: "", timeout: "15", bytes: "65536" });
  const [termStatus, setTermStatus] = useState<{ enabled: boolean; available: boolean } | null>(null);

  const creating = current === null;

  // Universo de skills (seed do deployment) + toggles vigentes do grupo.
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
      if (uni.status === "rejected") setError(String(uni.reason));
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
      /* flags ilegíveis: mantém os defaults */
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
      /* flags ilegíveis: mantém os defaults */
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
        /* recomeça de {} */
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
      setError(String(e));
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
        /* recomeça de {} */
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
      const t = num(sock.timeout);
      const b = num(sock.bytes);
      if (t !== undefined) next.socket_timeout_s = t;
      if (b !== undefined) next.socket_max_bytes = b;
      const updated = await api<GroupRow>("PATCH", `/admin/groups/${current.id}`, { flags: next });
      setCurrent(updated);
      onGroupsChanged();
    } catch (e) {
      setError(String(e));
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

  /** Cria (POST) ou salva (PATCH parcial — campo ausente fica intocado). */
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
          // PATCH parcial: vazio = manter (não dá para voltar a ilimitado — API sem null explícito)
          ...(Number.isFinite(quota) ? { quota_monthly_usd: quota } : {}),
          ...(Number.isFinite(gate) ? { gate_weekly_pct: gate } : {}),
        });
        setCurrent(updated);
        onGroupsChanged();
        onUsersChanged();
      }
    } catch (e) {
      setError(String(e));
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
      setError(String(e));
    } finally {
      setSaving(false);
    }
  }

  async function removeMember(u: UserRow) {
    if (!current) return;
    const fallback = groups.find((g) => g.name === "default");
    if (!fallback) {
      setError("grupo “default” não existe neste deployment — crie-o para remover membros");
      return;
    }
    setError("");
    try {
      await putUserGroup(u.id, fallback.id); // sair do grupo = ir para o default (ilimitado)
      onUsersChanged();
      onGroupsChanged();
    } catch (e) {
      setError(String(e));
    }
  }

  async function toggleSkill(name: string, enabled: boolean) {
    if (!current) return;
    setError("");
    try {
      await api("PUT", `/admin/groups/${current.id}/skills/${encodeURIComponent(name)}`, { enabled });
      setSkills((prev) => ({ ...prev, [name]: enabled }));
      onGroupsChanged(); // contagem da coluna "skills ligadas"
    } catch (e) {
      setError(String(e));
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
      title={creating ? "Novo grupo" : `Grupo — ${current?.name ?? ""}`}
      onClose={onClose}
    >
      {error && <div className="banner" style={{ marginBottom: "var(--space-3)" }}>{error}</div>}

      <div className="settings-body">
        {!creating && (
          <nav className="settings-nav" aria-label="Seções do grupo">
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`settings-nav-item ${section === s.id ? "active" : ""}`}
                aria-current={section === s.id}
                onClick={() => setSection(s.id)}
              >
                {s.label}
              </button>
            ))}
          </nav>
        )}

        <div className="settings-content">
          {/* ── Geral ──────────────────────────────────────────────────── */}
          {section === "geral" && (
            <section className="settings-section admin-dsec">
              <h3>Geral</h3>
              <p className="settings-help">
                Quota mensal em US$ {creating ? "(vazio = ilimitado)" : "(vazio = manter a atual)"};
                gate semanal = % do teto liberado por semana.
              </p>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>Nome</span>
                  <input
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    placeholder="ex.: equipe-a"
                  />
                </label>
                <label className="settings-field">
                  <span>Quota mensal US$</span>
                  <input
                    value={form.quota}
                    inputMode="decimal"
                    onChange={(e) => setForm({ ...form, quota: e.target.value })}
                    placeholder={creating ? "vazio = ilimitado" : "—"}
                  />
                </label>
                <label className="settings-field">
                  <span>Gate semanal %</span>
                  <input
                    value={form.gate}
                    inputMode="decimal"
                    onChange={(e) => setForm({ ...form, gate: e.target.value })}
                  />
                </label>
              </div>
              {!creating && flags != null && Object.keys(flags).length > 0 && (
                <p className="muted t-caption" style={{ marginTop: "var(--space-2)" }}>
                  flags: <code>{current?.flags_json}</code> — edição completa na fase de modelos
                </p>
              )}
              <div className="row" style={{ justifyContent: "flex-end", marginTop: "var(--space-3)" }}>
                <Button
                  variant="primary"
                  loading={saving}
                  disabled={!form.name.trim()}
                  onClick={() => void save()}
                >
                  {creating ? "Criar grupo" : "Salvar"}
                </Button>
              </div>
            </section>
          )}

          {/* ── Membros ────────────────────────────────────────────────── */}
          {!creating && section === "membros" && current && (
            <section className="settings-section admin-dsec">
              <h3>Membros</h3>
              <p className="settings-help">
                Associar/remover usa PUT /admin/users/&#123;id&#125; — sair do grupo vai para o
                grupo “default” (ilimitado). O teto do grupo novo já vale para baixo.
              </p>
              <div className="cred-list">
                {members.map((u) => (
                  <div key={u.id} className="cred-item">
                    <span className="cred-name">{u.email}</span>
                    <button
                      className="icon-btn danger"
                      title={`Remover ${u.email} do grupo`}
                      aria-label={`Remover ${u.email} do grupo`}
                      onClick={() => setRemoveTarget(u)}
                    >
                      ✕
                    </button>
                  </div>
                ))}
                {members.length === 0 && <p className="muted">nenhum membro</p>}
              </div>
              {nonMembers.length > 0 && (
                <div className="row" style={{ marginTop: "var(--space-3)" }}>
                  <select
                    multiple
                    size={Math.min(5, nonMembers.length)}
                    aria-label="Usuários fora do grupo"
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
                    Adicionar ({addIds.length || "0"})
                  </Button>
                </div>
              )}
            </section>
          )}

          {/* ── Skills ─────────────────────────────────────────────────── */}
          {!creating && section === "skills" && current && (
            <section className="settings-section admin-dsec">
              <h3>Skills</h3>
              <p className="settings-help">
                Universo = seed do deployment. Ligada, concede além do seed;
                desligada, a skill sai do catálogo dos membros do grupo.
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
                        {enabled ? "permitida" : "negada"}
                      </label>
                    </div>
                  );
                })}
                {universe.length === 0 && <p className="muted">nenhuma skill no deployment</p>}
              </div>
            </section>
          )}

          {/* ── Modelos (slot da fase de modelos) ──────────────────────── */}
          {!creating && section === "modelos" && (
            <section className="settings-section admin-dsec">
              <h3>Modelos</h3>
              <p className="settings-help">
                Gate de modelos por grupo (flags {"{models: […]}"}): a
                configuração chega com a fase de modelos.
              </p>
              {flags != null && Array.isArray(flags.models) && flags.models.length > 0 ? (
                <p className="t-caption">
                  Restrição atual: <code>{(flags.models as string[]).join(", ")}</code>
                </p>
              ) : (
                <p className="muted">nenhuma restrição — todos os modelos do deployment</p>
              )}
            </section>
          )}
          {/* ── Terminal no servidor ───────────────────────────────────── */}
          {!creating && section === "terminal" && (
            <section className="settings-section admin-dsec">
              <h3>Terminal no servidor</h3>
              <p className="settings-help">
                Sem o satélite conectado, os membros deste grupo podem rodar comandos num
                sandbox isolado no servidor (sem acesso à máquina deles). Cada comando pede
                confirmação no chat. Com o satélite conectado, ele sempre tem prioridade.
              </p>
              {termStatus && (
                <p className="t-caption">
                  Sandbox do servidor:{" "}
                  {!termStatus.enabled
                    ? "desligado no platform.toml ([terminal] enabled)"
                    : termStatus.available
                      ? "pronto"
                      : "Docker ou imagem indisponível — veja docs/server-terminal.md"}
                </p>
              )}
              <label className="settings-field">
                <span>Liberar terminal no servidor</span>
                <input
                  type="checkbox"
                  checked={term.on}
                  onChange={(e) => setTerm({ ...term, on: e.target.checked })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>CPUs</span>
                  <input value={term.cpu} inputMode="decimal" onChange={(e) => setTerm({ ...term, cpu: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Memória (MB)</span>
                  <input value={term.mem} inputMode="numeric" onChange={(e) => setTerm({ ...term, mem: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Tempo máx. por comando (s)</span>
                  <input value={term.timeout} inputMode="numeric" onChange={(e) => setTerm({ ...term, timeout: e.target.value })} />
                </label>
              </div>
              <label className="settings-field">
                <span>Domínios permitidos (um por linha) — rede filtrada por proxy</span>
                <textarea
                  rows={4}
                  value={term.egress}
                  placeholder={"pypi.org\n*.pythonhosted.org\nregistry.npmjs.org\napi.exemplo.com:8443"}
                  onChange={(e) => setTerm({ ...term, egress: e.target.value })}
                />
                <span className="t-caption">
                  Vazio = sem rede. <code>*.dominio</code> libera subdomínios (não o próprio
                  domínio); sem porta = só 80 e 443; <code>host:*</code> qualquer porta. Destinos
                  internos (IPs privados, metadata) são sempre bloqueados.
                </span>
              </label>
              <label className="settings-field">
                <span>Rede total, sem filtro (a lista acima, se houver, tem prioridade)</span>
                <input
                  type="checkbox"
                  checked={term.network}
                  onChange={(e) => setTerm({ ...term, network: e.target.checked })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>Jobs em segundo plano (0 = desligado)</span>
                  <input value={term.jobs} inputMode="numeric" onChange={(e) => setTerm({ ...term, jobs: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Duração máx. de um job (s)</span>
                  <input value={term.jobTimeout} inputMode="numeric" onChange={(e) => setTerm({ ...term, jobTimeout: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Cota de disco do /workspace (MB, 0 = sem cota)</span>
                  <input value={term.disk} inputMode="numeric" onChange={(e) => setTerm({ ...term, disk: e.target.value })} />
                </label>
              </div>
              <Button variant="primary" onClick={() => void saveTerminal()} disabled={saving}>
                {saving ? "Salvando…" : "Salvar terminal"}
              </Button>
            </section>
          )}
          {/* ── Socket no servidor ─────────────────────────────────────── */}
          {!creating && section === "socket" && (
            <section className="settings-section admin-dsec">
              <h3>Socket no servidor</h3>
              <p className="settings-help">
                Permite que skills dos membros deste grupo abram uma conexão TCP/UDP a partir do
                servidor (ex.: consultas MX). Só valem os destinos da lista abaixo; endereços
                privados/loopback só se o IP for listado literalmente. Cada chamada é auditada.
              </p>
              <label className="settings-field">
                <span>Liberar socket no servidor</span>
                <input
                  type="checkbox"
                  checked={sock.on}
                  onChange={(e) => setSock({ ...sock, on: e.target.checked })}
                />
              </label>
              <label className="settings-field">
                <span>Liberar todos os destinos públicos (sem filtro de host/porta)</span>
                <input
                  type="checkbox"
                  checked={sock.all}
                  onChange={(e) => setSock({ ...sock, all: e.target.checked })}
                />
                <span className="t-caption">
                  IPs privados, loopback e metadata continuam bloqueados, a menos que o IP seja
                  listado literalmente abaixo.
                </span>
              </label>
              <label className="settings-field">
                <span>Destinos permitidos (um por linha: host:porta, host:*, *.dominio:porta)</span>
                <textarea
                  rows={6}
                  value={sock.allow}
                  placeholder={"mx.exemplo.com:2000\n*.exemplo.com:25"}
                  onChange={(e) => setSock({ ...sock, allow: e.target.value })}
                />
              </label>
              <div className="admin-form-grid">
                <label className="settings-field">
                  <span>Tempo máx. por chamada (s)</span>
                  <input value={sock.timeout} inputMode="numeric" onChange={(e) => setSock({ ...sock, timeout: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Máx. de bytes lidos</span>
                  <input value={sock.bytes} inputMode="numeric" onChange={(e) => setSock({ ...sock, bytes: e.target.value })} />
                </label>
              </div>
              <Button variant="primary" onClick={() => void saveSocket()} disabled={saving}>
                {saving ? "Salvando…" : "Salvar socket"}
              </Button>
            </section>
          )}
        </div>
      </div>

      <footer className="settings-footer">
        <Button onClick={onClose}>Fechar</Button>
      </footer>

      <ConfirmDialog
        open={removeTarget !== null}
        destructive
        title="Remover do grupo"
        message={
          removeTarget
            ? `Mover ${removeTarget.email} para o grupo “default” (ilimitado)? O teto do grupo atual deixa de valer.`
            : ""
        }
        confirmLabel="Mover para default"
        onConfirm={() => {
          if (removeTarget) void removeMember(removeTarget);
        }}
        onClose={() => setRemoveTarget(null)}
      />
    </Dialog>
  );
}
