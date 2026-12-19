// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Diálogo wide de criação/edição de um provedor (base URL + chave de API +
// flag local/privado + fallback legado de env var).
//
// A chave nunca volta do servidor: o GET só traz has_key e aqui não há
// pré-população — "chave configurada ✓" + "Substituir" revelam o campo
// secret. Na escrita, api_key ausente/null não altera a chave existente e
// "" remove (explicado no help do campo). O valor fica criptografado
// (Fernet) no servidor e só sai dele para chamar o provedor por dentro.
// Excluir provedor com modelos ligados falha 409 provider_in_use — o
// motivo aparece no banner local do diálogo.

import { useEffect, useState } from "react";
import { useT } from "../../i18n";
import { ConfirmDialog, Dialog } from "../ui";
import { Button } from "../Button";
import {
  createProvider,
  deleteProvider,
  describeModelError,
  describeProbeError,
  patchProvider,
  probeProviderModels,
  strategyLabel,
  type ProviderRow,
  type ProviderWrite,
} from "../../apiModels";

// Texto traduzido com um trecho em <strong>: a chave leva o marcador no lugar do trecho.
const SPLIT = "\u0001";
function withStrong(text: string, strong: string) {
  const [a, b] = text.split(SPLIT);
  return (
    <>
      {a}
      <strong>{strong}</strong>
      {b}
    </>
  );
}

// Mesmos patterns aceitos pelo servidor — validamos local para feedback
// imediato, mas o motivo definitivo de qualquer erro vem do backend.
const NAME_MAX = 100;
const ENV_RE = /^[A-Z][A-Z0-9_]*$/;
const URL_RE = /^https?:\/\/\S+/;

type FormState = {
  name: string;
  base_url: string;
  api_key_env: string;
  local: boolean;
  enabled: boolean;
};

function formFrom(row: ProviderRow | null): FormState {
  return {
    name: row?.name ?? "",
    base_url: row?.base_url ?? "",
    api_key_env: row?.api_key_env ?? "",
    local: row?.local ?? false,
    enabled: row?.enabled ?? true,
  };
}

/** Intenção sobre a chave armazenada: manter, substituir (campo digitado)
 * ou remover — remover é ação EXPLÍCITA, nunca "campo vazio + salvar". */
type KeyMode = "keep" | "replace" | "remove";

/** Monta o corpo da escrita com a semântica da chave do servidor (ausente =
 * não altera, "" = remove, valor = cifra e grava): só envia api_key quando
 * algo foi digitado, ou "" quando o admin escolheu "Remover chave". O valor
 * digitado vai exato (sem trim). */
function payloadOf(form: FormState, apiKey: string, keyMode: KeyMode): ProviderWrite {
  const body: ProviderWrite = {
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    api_key_env: form.api_key_env.trim(),
    local: form.local,
    enabled: form.enabled,
  };
  if (keyMode === "remove") body.api_key = "";
  else if (apiKey.length > 0) body.api_key = apiKey;
  return body;
}

export function ProviderDialog({
  open,
  provider,
  onClose,
  onSaved,
}: {
  open: boolean;
  /** Row selecionada — null = criação. */
  provider: ProviderRow | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useT();
  const editing = provider !== null;
  const [form, setForm] = useState<FormState>(() => formFrom(provider));
  // Estado do campo secret — nunca pré-populado: o servidor não devolve a
  // chave (só has_key) e não há como nem motivo reconstruí-la aqui.
  const [apiKey, setApiKey] = useState("");
  const [keyMode, setKeyMode] = useState<KeyMode>("keep");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // "Testar conexão": probe server-side com a chave JÁ SALVA do provedor.
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  // Re-sincroniza quando o diálogo abre para outro provedor (ou p/ criação).
  useEffect(() => {
    if (open) {
      setForm(formFrom(provider));
      setApiKey("");
      setKeyMode("keep");
      setError("");
      setConfirmDelete(false);
      setTesting(false);
      setTestResult(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider?.id]);

  const nameOk = form.name.trim().length > 0 && form.name.trim().length <= NAME_MAX;
  const urlOk = URL_RE.test(form.base_url.trim());
  // Env var virou fallback legado — vazio vale (a chave configurada ou a
  // ausência de auth de provedores locais cobre o resto).
  const envOk = form.api_key_env.trim() === "" || ENV_RE.test(form.api_key_env.trim());
  const canSave = nameOk && urlOk && envOk && !saving;

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    if (!canSave) return;
    setSaving(true);
    setError("");
    try {
      const body = payloadOf(form, apiKey, keyMode);
      if (editing && provider) {
        await patchProvider(provider.id, body);
      } else {
        await createProvider(body);
      }
      onSaved();
      onClose();
    } catch (e) {
      setError(describeModelError(e));
    } finally {
      setSaving(false);
    }
  }

  async function testConnection() {
    if (!provider) return;
    setTesting(true);
    setTestResult(null);
    try {
      const list = await probeProviderModels(provider.id);
      setTestResult({
        ok: true,
        text: t("admin.providerDialog.testOk", { n: list.length }),
      });
    } catch (e) {
      setTestResult({ ok: false, text: describeProbeError(e) });
    } finally {
      setTesting(false);
    }
  }

  async function remove() {
    if (!provider) return;
    setError("");
    try {
      await deleteProvider(provider.id);
      onSaved();
      onClose();
    } catch (e) {
      // 409 típico: provider_in_use — modelos ainda ligados a ele.
      setError(describeModelError(e));
    }
  }

  const hasKey = editing && provider?.has_key === true;

  return (
    <>
      <Dialog
        open={open}
        title={editing ? t("admin.providerDialog.titleEdit", { name: provider?.name ?? "" }) : t("admin.providers.new")}
        onClose={onClose}
        wide
        actions={
          <div className="model-dialog-actions">
            <Button
              variant="ghost"
              disabled={!editing || testing}
              loading={testing}
              title={editing ? undefined : t("admin.providerDialog.testNeedsSave")}
              onClick={() => void testConnection()}
            >
              {t("admin.providerDialog.test")}
            </Button>
            {testResult && (
              <span
                className={`provider-test-result ${testResult.ok ? "ok" : "fail"}`}
                role="status"
              >
                {testResult.text}
              </span>
            )}
            {editing && (
              <Button variant="destructive" onClick={() => setConfirmDelete(true)}>
                {t("common.delete")}
              </Button>
            )}
            <span className="model-dialog-grow" />
            <Button variant="secondary" onClick={onClose}>
              {t("common.close")}
            </Button>
            <Button variant="primary" onClick={() => void save()} disabled={!canSave} loading={saving}>
              {t("common.save")}
            </Button>
          </div>
        }
      >
        {error && <div className="banner">{error}</div>}
        <p className="muted settings-help">
          {t("admin.providerDialog.intro")}
        </p>
        <div className="model-form">
          <label className="model-field">
            <span>{t("admin.providerDialog.name")}</span>
            <input
              value={form.name}
              disabled={editing}
              placeholder={t("admin.providerDialog.namePlaceholder")}
              onChange={(e) => set("name", e.target.value)}
            />
            {editing && (
              <p className="model-field-hint">{t("admin.providerDialog.nameLocked")}</p>
            )}
          </label>
          {/* div, não label: com botões dentro, clicar no rótulo acionaria
              o primeiro botão (button é "labelable"). */}
          <div className="model-field">
            <span>{t("admin.providerDialog.apiKey")}</span>
            {hasKey && keyMode === "keep" ? (
              <div className="provider-key-row">
                <span className="provider-key-ok">{t("admin.providerDialog.keySet")}</span>
                <Button
                  variant="secondary"
                  size="compact"
                  onClick={() => {
                    setKeyMode("replace");
                    setApiKey("");
                  }}
                >
                  {t("admin.providerDialog.replace")}
                </Button>
                <Button variant="secondary" size="compact" onClick={() => setKeyMode("remove")}>
                  {t("admin.providerDialog.removeKey")}
                </Button>
              </div>
            ) : hasKey && keyMode === "remove" ? (
              <div className="provider-key-row">
                <span className="provider-key-removed">{t("admin.providerDialog.keyWillRemove")}</span>
                <Button variant="secondary" size="compact" onClick={() => setKeyMode("keep")}>
                  {t("admin.providerDialog.undo")}
                </Button>
              </div>
            ) : (
              <div className="provider-key-row">
                <input
                  type="password"
                  aria-label={t("admin.providerDialog.apiKey")}
                  value={apiKey}
                  autoComplete="new-password"
                  placeholder={t("admin.providerDialog.keyPlaceholder")}
                  onChange={(e) => setApiKey(e.target.value)}
                />
                {hasKey && (
                  <Button
                    variant="secondary"
                    size="compact"
                    onClick={() => {
                      setKeyMode("keep");
                      setApiKey("");
                    }}
                  >
                    {t("common.cancel")}
                  </Button>
                )}
              </div>
            )}
            <p className="model-field-hint">
              {hasKey && keyMode === "replace"
                ? t("admin.providerDialog.keyHintReplace")
                : t("admin.providerDialog.keyHint")}
            </p>
          </div>
          <label className="model-field model-span-2">
            <span>Base URL</span>
            <input
              value={form.base_url}
              placeholder="https://openrouter.ai/api/v1"
              onChange={(e) => set("base_url", e.target.value)}
            />
          </label>
          <label className="model-field model-span-2">
            <span>{t("admin.providerDialog.envVar")}</span>
            <input
              value={form.api_key_env}
              placeholder="OPENROUTER_API_KEY"
              onChange={(e) => set("api_key_env", e.target.value)}
            />
            <p className="model-field-hint">
              {t("admin.providerDialog.envHint")}
            </p>
          </label>
        </div>
        <div className="model-flags">
          <label>
            <input
              type="checkbox"
              checked={form.local}
              onChange={(e) => set("local", e.target.checked)}
            />
            {t("admin.providerDialog.local")}
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set("enabled", e.target.checked)}
            />
            {t("admin.providerDialog.enabled")}
          </label>
        </div>
        <p className="model-field-hint">
          {withStrong(t("admin.providerDialog.localHint", { strategy: SPLIT }), strategyLabel("local"))}
        </p>
      </Dialog>

      <ConfirmDialog
        open={confirmDelete}
        title={t("admin.providerDialog.deleteTitle")}
        message={t("admin.providerDialog.deleteMsg", { name: provider?.name ?? "" })}
        confirmLabel={t("common.delete")}
        destructive
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(false)}
      />
    </>
  );
}
