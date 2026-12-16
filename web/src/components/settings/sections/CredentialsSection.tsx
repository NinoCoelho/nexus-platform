// Seção "Credenciais" do diálogo de configurações.
//
// Busca e gerencia as credenciais do usuário por conta própria — o shell
// não busca nada: a seção só monta quando fica ativa (effect de mount).

import { useEffect, useState } from "react";
import { KeyRound, Trash2 } from "lucide-react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";

type Cred = { id: string; name: string; kind: string; origin: string; active?: boolean | null };

export function CredentialsSection() {
  const { t } = useT();
  const [creds, setCreds] = useState<Cred[]>([]);
  const [credForm, setCredForm] = useState({ name: "", value: "", kind: "api-key" });
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      try {
        setCreds(await api<Cred[]>("GET", "/api/credentials"));
      } catch (e) {
        setError(errorMessage(e));
      }
    })();
  }, []);

  async function addCred() {
    if (!credForm.name.trim() || !credForm.value) return;
    try {
      await api("POST", "/api/credentials", credForm);
      setCredForm({ name: "", value: "", kind: "api-key" });
      setCreds(await api<Cred[]>("GET", "/api/credentials"));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function delCred(id: string) {
    try {
      await api("DELETE", `/api/credentials/${id}`);
      setCreds((prev) => prev.filter((cr) => cr.id !== id));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}

      <section className="settings-section">
        <h3>{t("settings.cred.title")}</h3>
        <p className="muted settings-help">
          {t("settings.cred.help")}
        </p>
        <div className="cred-list">
          {creds.map((cr) => (
            <div key={cr.id} className="cred-item">
              <KeyRound size={14} />
              <span className="cred-name">{cr.name}</span>
              <span className={`cred-origin ${cr.origin}`}>{cr.origin}</span>
              <span className="cred-kind">{cr.kind}</span>
              {cr.active === false && (
                <span className="cred-pending" title={t("settings.cred.pendingHelp")}>{t("settings.cred.pending")}</span>
              )}
              {cr.origin === "user" && (
                <button className="icon-btn" title={t("settings.cred.remove")} aria-label={t("settings.cred.removeNamed", { name: cr.name })} onClick={() => void delCred(cr.id)}>
                  <Trash2 size={13} />
                </button>
              )}
            </div>
          ))}
          {creds.length === 0 && <p className="muted">{t("settings.cred.empty")}</p>}
        </div>
        <div className="settings-form">
          <label className="settings-field">
            <span>{t("settings.cred.name")}</span>
            <input
              placeholder={t("settings.cred.namePlaceholder")}
              value={credForm.name}
              onChange={(e) => setCredForm({ ...credForm, name: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>{t("settings.cred.kind")}</span>
            <select value={credForm.kind} onChange={(e) => setCredForm({ ...credForm, kind: e.target.value })}>
              <option value="api-key">api-key</option>
              <option value="token">token</option>
              <option value="secret">secret</option>
              <option value="login">login</option>
            </select>
          </label>
          <label className="settings-field">
            <span>{t("settings.cred.value")}</span>
            <input
              type="password"
              placeholder={t("settings.cred.valuePlaceholder")}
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
            {t("settings.cred.add")}
          </Button>
        </div>
      </section>
    </>
  );
}
