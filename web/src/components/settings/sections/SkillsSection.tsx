// Seção "Skills" do diálogo de configurações.
//
// Busca o catálogo de skills por conta própria — a seção só monta quando
// fica ativa (effect de mount).

import { useEffect, useState } from "react";

import { api } from "../../../api";

type Skill = { name: string; enabled: boolean };

export function SkillsSection() {
  const [skills, setSkills] = useState<Skill[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const data = await api<{ skills: Skill[] }>("GET", "/api/skills");
        setSkills(data.skills ?? []);
      } catch (e) {
        setError(String(e));
      }
    })();
  }, []);

  async function toggleSkill(name: string, enabled: boolean) {
    try {
      await api("PUT", `/api/skills/${encodeURIComponent(name)}/enabled`, { enabled });
      setSkills((prev) => prev.map((sk) => (sk.name === name ? { ...sk, enabled } : sk)));
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}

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
              <span className="skill-state">{sk.enabled ? "ligada" : "desligada"}</span>
              <button
                type="button"
                role="switch"
                aria-checked={sk.enabled}
                aria-label={`Skill ${sk.name}`}
                className="switch"
                onClick={() => void toggleSkill(sk.name, !sk.enabled)}
              >
                <span className="switch-thumb" />
              </button>
            </div>
          ))}
          {skills.length === 0 && <p className="muted">nenhuma skill no seu plano</p>}
        </div>
      </section>
    </>
  );
}
