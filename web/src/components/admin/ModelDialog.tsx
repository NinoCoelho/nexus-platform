// Diálogo wide de criação/edição de um modelo do catálogo.
//
// Políticas do backend (routes_models.py) espelhadas aqui: "auto" é nome
// reservado; api_key_env aceita só o NOME da env var (o valor da chave nunca
// é enviado ao servidor nem exibido); default é único — promover desmarca o
// anterior; remover/desabilitar o default ativo falha 409 e o motivo aparece
// no banner local do diálogo.

import { useEffect, useState } from "react";
import { ConfirmDialog, Dialog } from "../ui";
import { Button } from "../Button";
import {
  createModel,
  deleteModel,
  describeModelError,
  patchModel,
  type ModelRow,
} from "../../apiModels";

// Mesmos patterns aceitos pelo servidor — validamos local para feedback
// imediato, mas o motivo definitivo de qualquer 409 vem do backend.
const NAME_MAX = 100;
const UPSTREAM_MAX = 200;
const ENV_RE = /^[A-Z][A-Z0-9_]*$/;
const URL_RE = /^https?:\/\/\S+/;

type FormState = {
  name: string;
  base_url: string;
  api_key_env: string;
  upstream_model: string;
  input_price: string;
  output_price: string;
  is_default: boolean;
  enabled: boolean;
};

function formFrom(row: ModelRow | null): FormState {
  return {
    name: row?.name ?? "",
    base_url: row?.base_url ?? "",
    api_key_env: row?.api_key_env ?? "",
    upstream_model: row?.upstream_model ?? "",
    input_price: row ? String(row.input_price) : "0",
    output_price: row ? String(row.output_price) : "0",
    is_default: row?.is_default ?? false,
    enabled: row?.enabled ?? true,
  };
}

function priceOk(v: string): boolean {
  const n = parseFloat(v);
  return Number.isFinite(n) && n >= 0;
}

export function ModelDialog({
  open,
  model,
  onClose,
  onSaved,
}: {
  open: boolean;
  /** Row selecionada — null = criação. */
  model: ModelRow | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const editing = model !== null;
  const [form, setForm] = useState<FormState>(() => formFrom(model));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // Re-sincroniza quando o diálogo abre para outro modelo (ou p/ criação).
  useEffect(() => {
    if (open) {
      setForm(formFrom(model));
      setError("");
      setConfirmDelete(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, model?.name]);

  const nameOk =
    form.name.trim().length > 0 &&
    form.name.trim().length <= NAME_MAX &&
    form.name.trim().toLowerCase() !== "auto";
  const urlOk = URL_RE.test(form.base_url.trim());
  const envOk = ENV_RE.test(form.api_key_env.trim());
  const upstreamOk =
    form.upstream_model.trim().length > 0 && form.upstream_model.trim().length <= UPSTREAM_MAX;
  const pricesOk = priceOk(form.input_price) && priceOk(form.output_price);
  const canSave = nameOk && urlOk && envOk && upstreamOk && pricesOk && !saving;

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    if (!canSave) return;
    setSaving(true);
    setError("");
    try {
      const payload = {
        base_url: form.base_url.trim(),
        api_key_env: form.api_key_env.trim(),
        upstream_model: form.upstream_model.trim(),
        input_price: parseFloat(form.input_price) || 0,
        output_price: parseFloat(form.output_price) || 0,
        is_default: form.is_default,
        enabled: form.enabled,
      };
      if (editing && model) {
        await patchModel(model.name, payload);
      } else {
        await createModel({ name: form.name.trim(), ...payload });
      }
      onSaved();
      onClose();
    } catch (e) {
      setError(describeModelError(e));
    } finally {
      setSaving(false);
    }
  }

  async function toggleEnabled() {
    if (!model) return;
    setError("");
    try {
      const row = await patchModel(model.name, { enabled: !form.enabled });
      setForm(formFrom(row));
      onSaved();
    } catch (e) {
      setError(describeModelError(e));
    }
  }

  async function remove() {
    if (!model) return;
    setError("");
    try {
      await deleteModel(model.name);
      onSaved();
      onClose();
    } catch (e) {
      // 409 típico: é o default ativo — o motivo vem na mensagem.
      setError(describeModelError(e));
    }
  }

  return (
    <>
      <Dialog
        open={open}
        title={editing ? `Modelo — ${model?.name ?? ""}` : "Novo modelo"}
        onClose={onClose}
        wide
        actions={
          <div className="model-dialog-actions">
            {/* slot futuro: ping no upstream com a chave resolvida server-side */}
            <Button variant="ghost" disabled title="em breve">
              Testar conexão
            </Button>
            {editing && (
              <Button variant="ghost" onClick={() => void toggleEnabled()}>
                {form.enabled ? "Desabilitar" : "Habilitar"}
              </Button>
            )}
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
          O catálogo no banco é a verdade: depois de criado, o modelo vale para
          todos os envios (o proxy ignora o platform.toml). Preços são US$ por
          milhão de tokens, usados na medição de quota.
        </p>
        <div className="model-form">
          <label className="model-field">
            <span>Nome</span>
            <input
              value={form.name}
              disabled={editing}
              placeholder="ex.: claude-sonnet"
              onChange={(e) => set("name", e.target.value)}
            />
            {editing && <p className="model-field-hint">O nome é a chave do catálogo — não pode ser renomeado.</p>}
          </label>
          <label className="model-field">
            <span>Modelo upstream</span>
            <input
              value={form.upstream_model}
              placeholder="ex.: claude-sonnet-4-5"
              onChange={(e) => set("upstream_model", e.target.value)}
            />
          </label>
          <label className="model-field model-span-2">
            <span>Base URL</span>
            <input
              value={form.base_url}
              placeholder="https://api.anthropic.com/v1"
              onChange={(e) => set("base_url", e.target.value)}
            />
          </label>
          <label className="model-field model-span-2">
            <span>Env var da API key</span>
            <input
              value={form.api_key_env}
              placeholder="ANTHROPIC_API_KEY"
              onChange={(e) => set("api_key_env", e.target.value)}
            />
            <p className="model-field-hint">
              Guardamos só o NOME da variável de ambiente que contém a chave — o
              valor nunca é enviado ao servidor nem exibido aqui. Aceita
              maiúsculas, dígitos e "_" (ex.: ANTHROPIC_API_KEY).
            </p>
          </label>
          <label className="model-field">
            <span>Preço input (US$/Mtok)</span>
            <input
              value={form.input_price}
              inputMode="decimal"
              onChange={(e) => set("input_price", e.target.value)}
            />
          </label>
          <label className="model-field">
            <span>Preço output (US$/Mtok)</span>
            <input
              value={form.output_price}
              inputMode="decimal"
              onChange={(e) => set("output_price", e.target.value)}
            />
          </label>
        </div>
        <div className="model-flags">
          <label>
            <input
              type="checkbox"
              checked={form.is_default}
              onChange={(e) => set("is_default", e.target.checked)}
            />
            default (promove e desmarca o anterior)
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
      </Dialog>

      <ConfirmDialog
        open={confirmDelete}
        title="Excluir modelo"
        message={`Remover "${model?.name ?? ""}" do catálogo? Referências a ele no router são limpas junto.`}
        confirmLabel="Excluir"
        destructive
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(false)}
      />
    </>
  );
}
