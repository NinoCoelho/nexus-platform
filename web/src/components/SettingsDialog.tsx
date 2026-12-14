// Configurações do usuário (credenciais + skills) — diálogo coeso.
//
// Extraído do Chat.tsx: o mesmo diálogo serve ao botão de engrenagem da
// topbar (App.tsx). Os handlers falam com a API por si — o Chat não precisa
// saber.

import { useEffect, useState } from "react";
import { KeyRound, Trash2 } from "lucide-react";

import { api } from "../api";
import { Button } from "./Button";
import { Dialog } from "./ui";

type Cred = { id: string; name: string; kind: string; origin: string };
type Skill = { name: string; enabled: boolean };

export function SettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [creds, setCreds] = useState<Cred[]>([]);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [credForm, setCredForm] = useState({ name: "", value: "", kind: "api-key" });
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setError("");
    (async () => {
      try {
        setCreds(await api<Cred[]>("GET", "/api/credentials"));
        const data = await api<{ skills: Skill[] }>("GET", "/api/skills");
        setSkills(data.skills ?? []);
      } catch (e) {
        setError(String(e));
      }
    })();
  }, [open]);

  async function addCred() {
    if (!credForm.name.trim() || !credForm.value) return;
    try {
      await api("POST", "/api/credentials", credForm);
      setCredForm({ name: "", value: "", kind: "api-key" });
      setCreds(await api<Cred[]>("GET", "/api/credentials"));
    } catch (e) {
      setError(String(e));
    }
  }

  async function delCred(id: string) {
    try {
      await api("DELETE", `/api/credentials/${id}`);
      setCreds((prev) => prev.filter((cr) => cr.id !== id));
    } catch (e) {
      setError(String(e));
    }
  }

  async function toggleSkill(name: string, enabled: boolean) {
    try {
      await api("PUT", `/api/skills/${encodeURIComponent(name)}`, { enabled });
      setSkills((prev) => prev.map((sk) => (sk.name === name ? { ...sk, enabled } : sk)));
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <Dialog open={open} title="Configurações" onClose={onClose}>
      {error && <div className="banner">{error}</div>}

      <section className="settings-section">
        <h3>Credenciais</h3>
        <p className="muted settings-help">
          Chaves e tokens que suas skills usam. Valores nunca são exibidos de
          volta — salvar substitui. Credenciais <strong>org</strong> foram
          concedidas pelo admin (leitura: só metadados).
        </p>
        <div className="cred-list">
          {creds.map((cr) => (
            <div key={cr.id} className="cred-item">
              <KeyRound size={14} />
              <span className="cred-name">{cr.name}</span>
              <span className={`cred-origin ${cr.origin}`}>{cr.origin}</span>
              <span className="cred-kind">{cr.kind}</span>
              {cr.origin === "user" && (
                <button className="icon-btn" title="remover" aria-label={`remover ${cr.name}`} onClick={() => void delCred(cr.id)}>
                  <Trash2 size={13} />
                </button>
              )}
            </div>
          ))}
          {creds.length === 0 && <p className="muted">nenhuma credencial ainda</p>}
        </div>
        <div className="settings-form">
          <label className="settings-field">
            <span>Nome</span>
            <input
              placeholder="ex.: jira-token"
              value={credForm.name}
              onChange={(e) => setCredForm({ ...credForm, name: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>Tipo</span>
            <select value={credForm.kind} onChange={(e) => setCredForm({ ...credForm, kind: e.target.value })}>
              <option value="api-key">api-key</option>
              <option value="token">token</option>
              <option value="secret">secret</option>
              <option value="login">login</option>
            </select>
          </label>
          <label className="settings-field">
            <span>Valor</span>
            <input
              type="password"
              placeholder="salvo criptografado"
              value={credForm.value}
              onChange={(e) => setCredForm({ ...credForm, value: e.target.value })}
            />
          </label>
          <Button
            variant="primary"
            size="compact"
            onClick={() => void addCred()}
            disabled={!credForm.name.trim() || !credForm.value}
          >
            Adicionar
          </Button>
        </div>
      </section>

      <section className="settings-section">
        <h3>Skills</h3>
        <p className="muted settings-help">
          Desligue o que você não usa: a skill sai do catálogo do agente na
          próxima mensagem (religar devolve).
        </p>
        <div className="cred-list">
          {skills.map((sk) => (
            <div key={sk.name} className="cred-item skill-row">
              <span className="cred-name">{sk.name}</span>
              <label className="skill-toggle">
                <input
                  type="checkbox"
                  checked={sk.enabled}
                  onChange={(e) => void toggleSkill(sk.name, e.target.checked)}
                />
                {sk.enabled ? "ligada" : "desligada"}
              </label>
            </div>
          ))}
          {skills.length === 0 && <p className="muted">nenhuma skill no seu plano</p>}
        </div>
      </section>

      <footer className="settings-footer">
        <Button onClick={onClose}>Fechar</Button>
      </footer>
    </Dialog>
  );
}
