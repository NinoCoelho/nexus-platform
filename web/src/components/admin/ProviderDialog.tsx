// Diálogo wide de criação/edição de um provedor (base_url + o NOME da env
// var da chave + flag local/privado). Espelha as políticas do ModelDialog:
// api_key_env aceita só o NOME da variável (o valor da chave nunca é enviado
// ao servidor nem exibido); excluir provedor com modelos ligados falha 409
// provider_in_use e o motivo aparece no banner local do diálogo.

import { useEffect, useState } from "react";
import { ConfirmDialog, Dialog } from "../ui";
import { Button } from "../Button";
import {
  createProvider,
  deleteProvider,
  describeModelError,
  patchProvider,
  type ProviderPayload,
  type ProviderRow,
} from "../../apiModels";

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

function payloadOf(form: FormState): ProviderPayload {
  return {
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    api_key_env: form.api_key_env.trim(),
    local: form.local,
    enabled: form.enabled,
  };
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
  const editing = provider !== null;
  const [form, setForm] = useState<FormState>(() => formFrom(provider));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // Re-sincroniza quando o diálogo abre para outro provedor (ou p/ criação).
  useEffect(() => {
    if (open) {
      setForm(formFrom(provider));
      setError("");
      setConfirmDelete(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider?.id]);

  const nameOk = form.name.trim().length > 0 && form.name.trim().length <= NAME_MAX;
  const urlOk = URL_RE.test(form.base_url.trim());
  const envOk = ENV_RE.test(form.api_key_env.trim());
  const canSave = nameOk && urlOk && envOk && !saving;

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    if (!canSave) return;
    setSaving(true);
    setError("");
    try {
      if (editing && provider) {
        await patchProvider(provider.id, payloadOf(form));
      } else {
        await createProvider(payloadOf(form));
      }
      onSaved();
      onClose();
    } catch (e) {
      setError(describeModelError(e));
    } finally {
      setSaving(false);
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

  return (
    <>
      <Dialog
        open={open}
        title={editing ? `Provedor — ${provider?.name ?? ""}` : "Novo provedor"}
        onClose={onClose}
        wide
        actions={
          <div className="model-dialog-actions">
            {editing && (
              <Button variant="destructive" onClick={() => setConfirmDelete(true)}>
                Excluir
              </Button>
            )}
            <span className="model-dialog-grow" />
            <Button variant="secondary" onClick={onClose}>
              Fechar
            </Button>
            <Button variant="primary" onClick={() => void save()} disabled={!canSave} loading={saving}>
              Salvar
            </Button>
          </div>
        }
      >
        {error && <div className="banner">{error}</div>}
        <p className="muted settings-help">
          O provedor guarda a base URL e o NOME da env var da chave. Modelos
          ligados a ele herdam esses valores — a ligação vence sobre os campos
          próprios do modelo.
        </p>
        <div className="model-form">
          <label className="model-field">
            <span>Nome</span>
            <input
              value={form.name}
              disabled={editing}
              placeholder="ex.: openrouter"
              onChange={(e) => set("name", e.target.value)}
            />
            {editing && (
              <p className="model-field-hint">O nome é a chave do provedor — não pode ser renomeado.</p>
            )}
          </label>
          <label className="model-field">
            <span>Env var da API key</span>
            <input
              value={form.api_key_env}
              placeholder="OPENROUTER_API_KEY"
              onChange={(e) => set("api_key_env", e.target.value)}
            />
            <p className="model-field-hint">
              Guardamos só o NOME da variável de ambiente que contém a chave —
              o valor nunca é enviado ao servidor nem exibido aqui. Aceita
              maiúsculas, dígitos e "_" (ex.: OPENROUTER_API_KEY).
            </p>
          </label>
          <label className="model-field model-span-2">
            <span>Base URL</span>
            <input
              value={form.base_url}
              placeholder="https://openrouter.ai/api/v1"
              onChange={(e) => set("base_url", e.target.value)}
            />
          </label>
        </div>
        <div className="model-flags">
          <label>
            <input
              type="checkbox"
              checked={form.local}
              onChange={(e) => set("local", e.target.checked)}
            />
            provedor local/privado
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set("enabled", e.target.checked)}
            />
            habilitado
          </label>
        </div>
        <p className="model-field-hint">
          “Provedor local/privado” declara que os modelos dele rodam na sua
          infraestrutura — é o que habilita a estratégia{" "}
          <strong>Somente local</strong> (modelos de nuvem nunca entram nela).
        </p>
      </Dialog>

      <ConfirmDialog
        open={confirmDelete}
        title="Excluir provedor"
        message={`Remover "${provider?.name ?? ""}"? Só funciona se nenhum modelo estiver ligado a ele.`}
        confirmLabel="Excluir"
        destructive
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(false)}
      />
    </>
  );
}
