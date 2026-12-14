// Diálogo wide de criação/edição de um modelo do catálogo — fluxo v2.1:
// escolhe o PROVEDOR → "Buscar modelos" (proxy server-side com a chave dele;
// a chave nunca vai ao browser) → escolhe o MODELO NO PROVEDOR (upstream) →
// o NOME lógico vem pré-preenchido e fica editável (ex.: upstream
// "GLM5.3-Flash" → lógico "GLM-Flash"). Provedor e upstream são
// obrigatórios (422 sem); base_url/chave saem do provedor, não daqui.
//
// Quando o fetch não rodou ou falhou (provedores sem listagem), o campo de
// upstream vira input de texto livre — ninguém fica travado. Erros do probe
// viram banner LOCAL no diálogo. "auto" é nome reservado; default é único —
// promover desmarca o anterior; remover/desabilitar o default ativo falha
// 409 e o motivo aparece no banner.

import { useEffect, useRef, useState } from "react";
import { ConfirmDialog, Dialog } from "../ui";
import { Button } from "../Button";
import {
  createModel,
  deleteModel,
  describeModelError,
  describeProbeError,
  listAdminProviders,
  patchModel,
  probeProviderDetails,
  type ModelPatch,
  type ModelRow,
  type ProbeResult,
  type ModelPayload,
  type ProviderRow,
} from "../../apiModels";

const COMBO_LIMIT = 100;

/** Combobox pesquisável da lista do provedor (OpenRouter chega a centenas
 * de ids): digitar filtra por substring, ↑/↓/Enter/Esc, no máx. 100 itens
 * renderizados. Só aceita ids da lista — texto livre é o modo "manual". */
function UpstreamCombobox({
  value,
  options,
  onPick,
}: {
  value: string;
  options: string[];
  onPick: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const q = query.trim().toLowerCase();
  const all = q ? options.filter((o) => o.toLowerCase().includes(q)) : options;
  const shown = all.slice(0, COMBO_LIMIT);

  function pick(id: string) {
    onPick(id);
    setOpen(false);
    setQuery("");
  }

  return (
    <div
      className="combo"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
          setOpen(false);
          setQuery("");
        }
      }}
    >
      <input
        role="combobox"
        aria-expanded={open}
        aria-controls="upstream-listbox"
        aria-autocomplete="list"
        aria-label="Modelo no provedor (upstream)"
        placeholder="Buscar na lista do provedor…"
        value={open ? query : value}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setOpen(true);
            setActive((a) => Math.min(a + 1, shown.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(a - 1, 0));
          } else if (e.key === "Enter" && open && shown[active]) {
            e.preventDefault();
            pick(shown[active]);
          } else if (e.key === "Escape" && open) {
            e.stopPropagation();
            setOpen(false);
            setQuery("");
          }
        }}
      />
      {open && (
        <ul className="combo-list" id="upstream-listbox" role="listbox">
          {shown.length === 0 && <li className="combo-empty">nenhum modelo para “{query.trim()}”</li>}
          {shown.map((m, i) => (
            <li
              key={m}
              role="option"
              aria-selected={m === value}
              className={`combo-option${i === active ? " active" : ""}`}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => pick(m)}
            >
              {m}
            </li>
          ))}
          {all.length > shown.length && (
            <li className="combo-empty">
              +{all.length - shown.length} — refine a busca para ver mais
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

// Mesmos patterns aceitos pelo servidor — validamos local para feedback
// imediato, mas o motivo definitivo de qualquer 409 vem do backend.
const NAME_MAX = 100;
const UPSTREAM_MAX = 200;

type FormState = {
  /** Nome LÓGICO — identificador único; usage/tracking usam ele. */
  name: string;
  provider_id: string;
  /** Nome real do modelo no provedor. */
  upstream_model: string;
  input_price: string;
  output_price: string;
  is_default: boolean;
  enabled: boolean;
  /** Janela de contexto em tokens; "" = desconhecida. */
  context_window: string;
  vision: boolean;
};

const CTX_MIN = 1024;
const CTX_MAX = 10_000_000;

function ctxOk(v: string): boolean {
  if (v.trim() === "") return true;
  const n = Number(v);
  return Number.isInteger(n) && n >= CTX_MIN && n <= CTX_MAX;
}

function formFrom(row: ModelRow | null): FormState {
  return {
    name: row?.name ?? "",
    provider_id: row?.provider_id ?? "",
    upstream_model: row?.upstream_model ?? "",
    input_price: row ? String(row.input_price) : "0",
    output_price: row ? String(row.output_price) : "0",
    is_default: row?.is_default ?? false,
    enabled: row?.enabled ?? true,
    context_window: row?.context_window != null ? String(row.context_window) : "",
    vision: row?.vision ?? false,
  };
}

type ProbeState = "idle" | "ok" | "error" | "manual";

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
  // O nome pré-preenchido pelo upstream pode ser sobrescrito livremente;
  // depois da primeira edição manual o select para de pré-preencher.
  const [nameTouched, setNameTouched] = useState(editing);
  const [providers, setProviders] = useState<ProviderRow[]>([]);
  const [providersError, setProvidersError] = useState("");
  // Probe server-side da lista de modelos do provedor.
  const [probeState, setProbeState] = useState<ProbeState>("idle");
  const [probeModels, setProbeModels] = useState<string[]>([]);
  const [probeDetails, setProbeDetails] = useState<ProbeResult["details"]>({});
  const [probeError, setProbeError] = useState("");
  const [probing, setProbing] = useState(false);
  const probeSeq = useRef(0);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // Re-sincroniza quando o diálogo abre para outro modelo (ou p/ criação).
  useEffect(() => {
    if (open) {
      setForm(formFrom(model));
      setNameTouched(model !== null);
      setProbeState("idle");
      setProbeModels([]);
      setProbeDetails({});
      setProbeError("");
      setProbing(false);
      setError("");
      setConfirmDelete(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, model?.name]);

  // Provedores para o select — falha não bloqueia (aviso local; o motivo
  // completo segue no banner de salvar).
  useEffect(() => {
    if (!open || providers.length > 0) return;
    listAdminProviders()
      .then((rows) => {
        setProviders(rows);
        setProvidersError("");
      })
      .catch(() => setProvidersError("não foi possível carregar a lista de provedores"));
  }, [open, providers.length]);

  // Habilitados primeiro; na edição o provedor atual aparece mesmo
  // desabilitado (senão o select mostraria vazio).
  const providerOptions = providers.filter((p) => p.enabled || p.id === model?.provider_id);
  const selectedProvider = providers.find((p) => p.id === form.provider_id) ?? null;

  const nameOk =
    form.name.trim().length > 0 &&
    form.name.trim().length <= NAME_MAX &&
    form.name.trim().toLowerCase() !== "auto";
  const providerOk = form.provider_id !== "";
  const upstreamOk =
    form.upstream_model.trim().length > 0 && form.upstream_model.trim().length <= UPSTREAM_MAX;
  const pricesOk = priceOk(form.input_price) && priceOk(form.output_price);
  const ctxValid = ctxOk(form.context_window);
  const canSave = nameOk && providerOk && upstreamOk && pricesOk && ctxValid && !saving;

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  /** Busca a lista server-side (com a chave do provedor, sem passá-la ao
   * browser). Descarta respostas atrasadas de um provedor anterior. */
  async function runProbe(providerId: string) {
    if (!providerId) return;
    const seq = ++probeSeq.current;
    setProbing(true);
    setProbeError("");
    try {
      const res = await probeProviderDetails(providerId);
      if (seq !== probeSeq.current) return;
      setProbeModels(res.models);
      setProbeDetails(res.details);
      setProbeState("ok");
    } catch (e) {
      if (seq !== probeSeq.current) return;
      setProbeModels([]);
      setProbeDetails({});
      setProbeState("error");
      setProbeError(describeProbeError(e));
    } finally {
      if (seq === probeSeq.current) setProbing(false);
    }
  }

  function onProviderChange(id: string) {
    setForm((prev) => ({ ...prev, provider_id: id }));
    // A lista anterior era de outro provedor — volta ao estado inicial
    // (input livre) e, se um provedor válido ficou selecionado, dispara a
    // busca dele na hora.
    setProbeModels([]);
    setProbeDetails({});
    setProbeState("idle");
    setProbeError("");
    if (id) void runProbe(id);
  }

  /** Escolha na lista do provedor: preenche o upstream e pré-preenche o
   * nome lógico (que continua editável). O placeholder vazio não zera o
   * nome — só uma escolha real pré-preenche. */
  function onUpstreamPick(upstream: string) {
    // Janela de contexto: só pré-preenche quando o campo está vazio (nunca
    // sobrescreve o que o admin digitou) e o valor do provedor é válido.
    const probed = probeDetails[upstream]?.context_length;
    // Preços (US$/Mtok): mesma regra — só preenche campo ainda em 0/vazio.
    const unset = (v: string) => v.trim() === "" || Number(v) === 0;
    const pIn = probeDetails[upstream]?.input_price;
    const pOut = probeDetails[upstream]?.output_price;
    setForm((prev) => ({
      ...prev,
      upstream_model: upstream,
      name: nameTouched || !upstream ? prev.name : upstream,
      context_window:
        prev.context_window.trim() === "" && probed != null && ctxOk(String(probed))
          ? String(probed)
          : prev.context_window,
      input_price: pIn != null && unset(prev.input_price) ? String(pIn) : prev.input_price,
      output_price: pOut != null && unset(prev.output_price) ? String(pOut) : prev.output_price,
    }));
  }

  /** Opções do select de upstream — injeta o valor atual da edição quando
   * não veio na lista (provedor pode ter removido o id desde o cadastro). */
  const upstreamOptions = [...probeModels];
  if (form.upstream_model && !upstreamOptions.includes(form.upstream_model)) {
    upstreamOptions.unshift(form.upstream_model);
  }

  async function save() {
    if (!canSave) return;
    setSaving(true);
    setError("");
    try {
      const core: Omit<ModelPayload, "name"> = {
        provider_id: form.provider_id,
        upstream_model: form.upstream_model.trim(),
        input_price: parseFloat(form.input_price) || 0,
        output_price: parseFloat(form.output_price) || 0,
        is_default: form.is_default,
        enabled: form.enabled,
        vision: form.vision,
      };
      const ctx = form.context_window.trim() === "" ? null : Number(form.context_window);
      if (editing && model) {
        // null explícito limpa a janela (volta a "desconhecida").
        const patch: ModelPatch = { ...core, context_window: ctx };
        // Renome do nome LÓGICO — só vai quando mudou (o nome da URL é o
        // original; um backend que ainda não aceita renome só 422 com o
        // motivo no banner).
        const newName = form.name.trim();
        if (newName !== model.name) patch.name = newName;
        await patchModel(model.name, patch);
      } else {
        await createModel({ name: form.name.trim(), ...core, context_window: ctx });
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
      // PATCH parcial: só o estado — funciona mesmo com o provedor
      // desabilitado e não descarta edições em curso no formulário.
      const row = await patchModel(model.name, { enabled: !form.enabled });
      setForm((prev) => ({ ...prev, enabled: formFrom(row).enabled }));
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
          Cada modelo é um NOME lógico que aponta para um modelo real
          (upstream) num provedor. Sair uma versão nova = re-apontar o
          upstream mantendo o nome — o rastreio de uso continua pelo nome.
          Preços são US$ por milhão de tokens, usados na medição de quota.
        </p>
        {probeError && <div className="banner">{probeError}</div>}
        <div className="model-form">
          <label className="model-field model-span-2">
            <span>Provedor</span>
            <div className="model-prov-row">
              <select
                value={form.provider_id}
                onChange={(e) => onProviderChange(e.target.value)}
              >
                <option value="">— escolha o provedor —</option>
                {providerOptions.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.local ? " · local" : ""}
                    {!p.enabled ? " · desabilitado" : ""}
                  </option>
                ))}
              </select>
              <Button
                variant="secondary"
                size="compact"
                className="model-prov-fetch"
                disabled={!form.provider_id || probing}
                loading={probing}
                aria-label="Buscar modelos do provedor"
                onClick={() => void runProbe(form.provider_id)}
              >
                Buscar modelos
              </Button>
            </div>
            <p className="model-field-hint">
              {providersError ? (
                providersError
              ) : (
                <>
                  Obrigatório — a base URL e a chave vêm dele. “Buscar modelos”
                  lista no servidor, com a chave dele (que nunca vem para cá);
                  trocar de provedor busca de novo.
                </>
              )}
            </p>
          </label>
          <label className="model-field model-span-2">
            <span>Modelo no provedor (upstream)</span>
            {probeState === "ok" ? (
              <UpstreamCombobox
                value={form.upstream_model}
                options={upstreamOptions}
                onPick={onUpstreamPick}
              />
            ) : (
              <input
                value={form.upstream_model}
                placeholder="ex.: GLM5.3-Flash"
                onChange={(e) => set("upstream_model", e.target.value)}
              />
            )}
            <p className="model-field-hint">
              {probeState === "ok" ? (
                <>
                  {probeModels.length} modelo(s) listados pelo provedor —{" "}
                  <button
                    type="button"
                    className="linklike"
                    onClick={() => setProbeState("manual")}
                  >
                    digitar outro manualmente
                  </button>
                </>
              ) : probeState === "manual" ? (
                <>
                  Digitação manual —{" "}
                  <button
                    type="button"
                    className="linklike"
                    onClick={() => void runProbe(form.provider_id)}
                  >
                    voltar para a lista do provedor
                  </button>
                </>
              ) : probing ? (
                "buscando a lista do provedor…"
              ) : (
                selectedProvider
                  ? "Use “Buscar modelos” para listar — ou digite o nome real aqui (provedores sem listagem continuam usáveis)."
                  : "Escolha o provedor para buscar a lista — ou digite o nome real depois."
              )}
            </p>
          </label>
          <label className="model-field model-span-2">
            <span>Nome</span>
            <input
              value={form.name}
              placeholder="ex.: GLM-Flash"
              onChange={(e) => {
                setNameTouched(true);
                set("name", e.target.value);
              }}
            />
            <p className="model-field-hint">
              Nome exibido e usado no rastreio; pode diferir do modelo real no
              provedor (ex.: upstream “GLM5.3-Flash” → lógico “GLM-Flash”).
              {editing && " Renomear não re-aponta o histórico de uso — ele fica pelo nome antigo."}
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
          <label className="model-field">
            <span>Janela de contexto (tokens)</span>
            <input
              value={form.context_window}
              inputMode="numeric"
              placeholder="desconhecida"
              aria-invalid={!ctxValid}
              onChange={(e) => set("context_window", e.target.value.replace(/[^\d]/g, ""))}
            />
            <p className="model-field-hint">
              {ctxValid
                ? model?.context_window_effective && !model?.context_window
                  ? `Vazio = estimada pelo modelo upstream (${model.context_window_effective.toLocaleString("pt-BR")} tokens). Preencha para fixar.`
                  : "Vazio = estimada pelo modelo upstream quando conhecido; senão o worker usa 32k."
                : `Use um inteiro entre ${CTX_MIN.toLocaleString("pt-BR")} e ${CTX_MAX.toLocaleString("pt-BR")}.`}
            </p>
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
              checked={form.vision}
              onChange={(e) => set("vision", e.target.checked)}
            />
            Aceita imagens (visão)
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
        {selectedProvider && (
          <p className="model-field-hint">
            Base URL e chave são do provedor{" "}
            <strong>{selectedProvider.name}</strong> — edite lá.
          </p>
        )}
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
