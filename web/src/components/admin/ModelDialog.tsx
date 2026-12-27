// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Wide dialog to create/edit a catalog model — v2.1 flow:
// pick the PROVIDER → "Fetch models" (server-side proxy using its key;
// the key never reaches the browser) → pick the MODEL AT THE PROVIDER (upstream) →
// the logical NAME comes pre-filled and stays editable (e.g. upstream
// "GLM5.3-Flash" → logical "GLM-Flash"). Provider and upstream are
// required (422 without); base_url/key come from the provider, not from here.
//
// When the fetch did not run or failed (providers without listing), the
// upstream field becomes a free-text input — nobody gets stuck. Probe errors
// become a LOCAL banner in the dialog. "auto" is a reserved name; default is unique —
// promoting unmarks the previous one; removing/disabling the active default fails
// 409 and the reason shows in the banner.

import { useEffect, useRef, useState } from "react";
import { fmtDate, fmtNumber, hasKey, t, useT, type I18nKey } from "../../i18n";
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
  QUALITY_AXES,
  REASONING_LEVELS,
  testModelTools,
  type Deployment,
  type ModelPatch,
  type ModelQuality,
  type QualityAxis,
  type ReasoningLevel,
  type ModelRow,
  type ProbeResult,
  type ModelPayload,
  type ProviderRow,
  type SuggestMatch,
  type SuggestResult,
} from "../../apiModels";
import { StarRating } from "./StarRating";
import { SuggestValues } from "./SuggestValues";
import { draftFromSuggestion, type SuggestedField } from "./modelDraft";

// Translated text with a <strong> span: the key carries the marker in place of the span.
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

const COMBO_LIMIT = 100;

/** Searchable combobox for the provider list (OpenRouter returns hundreds
 * of ids): typing filters by substring, ↑/↓/Enter/Esc, max 100 items
 * rendered. Only accepts ids from the list — free text is the "manual" mode. */
function UpstreamCombobox({
  value,
  options,
  onPick,
}: {
  value: string;
  options: string[];
  onPick: (id: string) => void;
}) {
  const { t } = useT();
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
        aria-label={t("admin.modelDialog.upstream.label")}
        placeholder={t("admin.modelDialog.combo.placeholder")}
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
          {shown.length === 0 && <li className="combo-empty">{t("admin.modelDialog.combo.none", { q: query.trim() })}</li>}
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
              {t("admin.modelDialog.combo.more", { n: all.length - shown.length })}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

// Same patterns the server accepts — validated locally for feedback
// right away, but the final reason for any 409 comes from the backend.
const NAME_MAX = 100;
const UPSTREAM_MAX = 200;

type FormState = {
  /** LOGICAL name — unique identifier; usage/tracking use it. */
  name: string;
  provider_id: string;
  /** Nome real do modelo no provedor. */
  upstream_model: string;
  input_price: string;
  output_price: string;
  is_default: boolean;
  default_plan: boolean;
  default_execute: boolean;
  enabled: boolean;
  /** Janela de contexto em tokens; "" = desconhecida. */
  context_window: string;
  vision: boolean;
  reasoning_levels: ReasoningLevel[];
  /** 0–1 score per axis (float kept, untouched until the admin moves the
   * stars); null = not rated (key omitted). */
  quality: Record<QualityAxis, number | null>;
  deployment: Deployment;
  routing_enabled: boolean;
  allow_fallback: boolean;
  /** US$/Mtok; "" = unknown (≠ free). */
  cached_input_price: string;
};

// Labels per value (values are data and are not translated): resolved at use.
const levelLabel = (l: ReasoningLevel) => t(`admin.level.${l}` as I18nKey);
const qualityLabel = (ax: QualityAxis) => t(`admin.quality.${ax}` as I18nKey);
const deploymentLabel = (d: string) =>
  hasKey(`admin.deployment.${d}`) ? t(`admin.deployment.${d}` as I18nKey) : d;

/** Empty (unknown) or number ≥ 0. */
function optPriceOk(v: string): boolean {
  return v.trim() === "" || priceOk(v.replace(",", "."));
}

function qualityToPayload(q: Record<QualityAxis, number | null>): ModelQuality {
  const out: ModelQuality = {};
  for (const ax of QUALITY_AXES) {
    const v = q[ax];
    if (v != null) out[ax] = v;
  }
  return out;
}

function sameQuality(a: ModelQuality, b: ModelQuality): boolean {
  return QUALITY_AXES.every((ax) => a[ax] === b[ax]);
}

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
    default_plan: row?.default_plan ?? false,
    default_execute: row?.default_execute ?? false,
    enabled: row?.enabled ?? true,
    context_window: row?.context_window != null ? String(row.context_window) : "",
    vision: row?.vision ?? false,
    reasoning_levels: row?.reasoning_levels ?? [],
    quality: {
      coding: row?.quality.coding ?? null,
      reasoning: row?.quality.reasoning ?? null,
      writing: row?.quality.writing ?? null,
      general: row?.quality.general ?? null,
    },
    deployment: row?.deployment ?? "",
    routing_enabled: row?.routing_enabled ?? true,
    allow_fallback: row?.allow_fallback ?? true,
    cached_input_price: row?.cached_input_price != null ? String(row.cached_input_price) : "",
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
  /** Selected row — null = create. */
  model: ModelRow | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useT();
  const editing = model !== null;
  const [form, setForm] = useState<FormState>(() => formFrom(model));
  // The name pre-filled from upstream can be freely overwritten;
  // after the first manual edit the select stops pre-filling.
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
  // Draft from the catalog: fields marked "suggested" until the admin edits.
  const [suggested, setSuggested] = useState<SuggestedField[]>([]);
  const [suggestNote, setSuggestNote] = useState("");
  const [toolTest, setToolTest] = useState<{ busy?: boolean; ok?: boolean; error?: string }>({});
  const toolsOk = toolTest.ok ?? model?.tools_ok ?? null;

  // Re-syncs when the dialog opens for another model (or for creation).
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
      setSuggested([]);
      setSuggestNote("");
      setToolTest({});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, model?.name]);

  // Providers for the select — failure does not block (local warning; the full
  // reason stays in the save banner).
  useEffect(() => {
    if (!open || providers.length > 0) return;
    listAdminProviders()
      .then((rows) => {
        setProviders(rows);
        setProvidersError("");
      })
      .catch(() => setProvidersError(t("admin.modelDialog.providersLoadError")));
  }, [open, providers.length]);

  // Enabled first; when editing, the current provider shows even
  // if disabled (otherwise the select would appear empty).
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
  const cachedOk = optPriceOk(form.cached_input_price);
  const canSave =
    nameOk && providerOk && upstreamOk && pricesOk && ctxValid && cachedOk && !saving;

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    setSuggested((prev) => prev.filter((f) => f !== key));
  }

  /** Applies the catalog suggestion as a draft (never saves, never touches
   * the quality stars). */
  function applySuggestion(m: SuggestMatch, res: SuggestResult) {
    const { values, fields } = draftFromSuggestion(m);
    setForm((prev) => ({ ...prev, ...values }));
    setSuggested(fields);
    const when = res.fetched_at ? new Date(res.fetched_at) : null;
    const date =
      when && !Number.isNaN(when.getTime()) ? ` (${fmtDate(when)})` : "";
    setSuggestNote(
      t("admin.modelDialog.suggestNote", { source: m.source || t("admin.modelDialog.catalog"), date }) +
        (fields.includes("reasoning_levels")
          ? " " + t("admin.modelDialog.suggestReasoningNote")
          : ""),
    );
  }

  function tag(f: SuggestedField) {
    return suggested.includes(f) ? <em className="suggest-tag">{t("admin.modelDialog.suggestedTag")}</em> : null;
  }

  function toggleLevel(l: ReasoningLevel, on: boolean) {
    setSuggested((prev) => prev.filter((f) => f !== "reasoning_levels"));
    setForm((prev) => ({
      ...prev,
      reasoning_levels: REASONING_LEVELS.filter((x) =>
        x === l ? on : prev.reasoning_levels.includes(x),
      ),
    }));
  }

  /** Fetches the list server-side (with the provider key, without passing it to the
   * browser). Discards late responses from a previous provider. */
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
    // Every Claude Code model takes images and an effort level; the listing cannot say so.
    const claude = !editing && providers.find((p) => p.id === id)?.kind === "claude_code";
    setForm((prev) => ({
      ...prev,
      provider_id: id,
      ...(claude ? { vision: true, reasoning_levels: [...REASONING_LEVELS] } : {}),
    }));
    // The previous list was from another provider — back to the initial state
    // (free input) and, if a valid provider remained selected, triggers its
    // fetch immediately.
    setProbeModels([]);
    setProbeDetails({});
    setProbeState("idle");
    setProbeError("");
    if (id) void runProbe(id);
  }

  /** Pick from the provider list: fills upstream and pre-fills the
   * logical name (which stays editable). The empty placeholder does not clear the
   * name — only a real pick pre-fills. */
  function onUpstreamPick(upstream: string) {
    // Context window: only pre-fills when the field is empty (never
    // overwrites what the admin typed) and the provider value is valid.
    const probed = probeDetails[upstream]?.context_length;
    // Prices (US$/Mtok): same rule — only fills a field still at 0/empty.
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

  /** Upstream select options — injects the current edit value when
   * it was not in the list (provider may have removed the id since registration). */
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
      const cachedStr = form.cached_input_price.trim().replace(",", ".");
      const cached = cachedStr === "" ? null : Number(cachedStr);
      const quality = qualityToPayload(form.quality);
      if (editing && model) {
        // Explicit null clears the window (back to "unknown").
        const patch: ModelPatch = { ...core, context_window: ctx };
        // Routing fields: only sent when changed (untouched = does not
        // overwrite what the server has); null clears the cached price.
        if (form.reasoning_levels.join() !== model.reasoning_levels.join()) {
          patch.reasoning_levels = form.reasoning_levels;
        }
        if (!sameQuality(quality, model.quality)) patch.quality = quality;
        if (form.deployment !== model.deployment) patch.deployment = form.deployment;
        if (form.routing_enabled !== model.routing_enabled) patch.routing_enabled = form.routing_enabled;
        if (form.allow_fallback !== model.allow_fallback) patch.allow_fallback = form.allow_fallback;
        if (cached !== model.cached_input_price) patch.cached_input_price = cached;
        // Chat roles: only when changed (resending "true" on a disabled model would give 409).
        if (form.default_plan !== model.default_plan) patch.default_plan = form.default_plan;
        if (form.default_execute !== model.default_execute) patch.default_execute = form.default_execute;
        // Rename of the LOGICAL name — only sent when changed (the URL name is the
        // original; a backend that does not accept rename yet just 422s with the
        // reason in the banner).
        const newName = form.name.trim();
        if (newName !== model.name) patch.name = newName;
        await patchModel(model.name, patch);
      } else {
        await createModel({
          name: form.name.trim(),
          ...core,
          context_window: ctx,
          reasoning_levels: form.reasoning_levels,
          quality,
          deployment: form.deployment,
          routing_enabled: form.routing_enabled,
          allow_fallback: form.allow_fallback,
          cached_input_price: cached,
          default_plan: form.default_plan,
          default_execute: form.default_execute,
        });
      }
      onSaved();
      onClose();
    } catch (e) {
      setError(describeModelError(e));
    } finally {
      setSaving(false);
    }
  }

  async function runToolTest() {
    if (!model) return;
    setToolTest({ busy: true });
    try {
      setToolTest({ ok: await testModelTools(model.name) });
      onSaved();
    } catch (e) {
      setToolTest({ error: describeModelError(e) });
    }
  }

  async function toggleEnabled() {
    if (!model) return;
    setError("");
    try {
      // Partial PATCH: state only — works even with the provider
      // disabled and does not discard in-progress form edits.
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
      // Typical 409: it is the active default — the reason comes in the message.
      setError(describeModelError(e));
    }
  }

  return (
    <>
      <Dialog
        open={open}
        title={editing ? t("admin.modelDialog.titleEdit", { name: model?.name ?? "" }) : t("admin.models.new")}
        onClose={onClose}
        wide
        actions={
          <div className="model-dialog-actions">
            {editing && (
              <Button variant="ghost" onClick={() => void toggleEnabled()}>
                {form.enabled ? t("admin.modelDialog.disable") : t("admin.modelDialog.enable")}
              </Button>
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
          {t("admin.modelDialog.intro")}
        </p>
        {probeError && <div className="banner">{probeError}</div>}
        <div className="model-form">
          <label className="model-field model-span-2">
            <span>{t("admin.modelDialog.provider")}</span>
            <div className="model-prov-row">
              <select
                value={form.provider_id}
                onChange={(e) => onProviderChange(e.target.value)}
              >
                <option value="">{t("admin.modelDialog.providerPick")}</option>
                {providerOptions.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.local ? ` · ${t("admin.modelDialog.provLocal")}` : ""}
                    {!p.enabled ? ` · ${t("admin.providers.badge.disabled")}` : ""}
                  </option>
                ))}
              </select>
              <Button
                variant="secondary"
                size="compact"
                className="model-prov-fetch"
                disabled={!form.provider_id || probing}
                loading={probing}
                aria-label={t("admin.modelDialog.fetchAria")}
                onClick={() => void runProbe(form.provider_id)}
              >
                {t("admin.modelDialog.fetch")}
              </Button>
            </div>
            <p className="model-field-hint">
              {providersError ? (
                providersError
              ) : (
                t("admin.modelDialog.providerHint")
              )}
            </p>
          </label>
          <label className="model-field model-span-2">
            <span>{t("admin.modelDialog.upstream.label")}</span>
            {probeState === "ok" ? (
              <UpstreamCombobox
                value={form.upstream_model}
                options={upstreamOptions}
                onPick={onUpstreamPick}
              />
            ) : (
              <input
                value={form.upstream_model}
                placeholder={t("admin.modelDialog.upstream.placeholder")}
                onChange={(e) => set("upstream_model", e.target.value)}
              />
            )}
            <p className="model-field-hint">
              {probeState === "ok" ? (
                <>
                  {t("admin.modelDialog.upstream.listed", { n: probeModels.length })}{" "}
                  <button
                    type="button"
                    className="linklike"
                    onClick={() => setProbeState("manual")}
                  >
                    {t("admin.modelDialog.upstream.manual")}
                  </button>
                </>
              ) : probeState === "manual" ? (
                <>
                  {t("admin.modelDialog.upstream.manualMode")}{" "}
                  <button
                    type="button"
                    className="linklike"
                    onClick={() => void runProbe(form.provider_id)}
                  >
                    {t("admin.modelDialog.upstream.backToList")}
                  </button>
                </>
              ) : probing ? (
                t("admin.modelDialog.upstream.fetching")
              ) : (
                selectedProvider
                  ? t("admin.modelDialog.upstream.hintSelected")
                  : t("admin.modelDialog.upstream.hintNone")
              )}
            </p>
          </label>
          <label className="model-field model-span-2">
            <span>{t("admin.modelDialog.name")}</span>
            <input
              value={form.name}
              placeholder={t("admin.modelDialog.namePlaceholder")}
              onChange={(e) => {
                setNameTouched(true);
                set("name", e.target.value);
              }}
            />
            <p className="model-field-hint">
              {t("admin.modelDialog.nameHint")}
              {editing && " " + t("admin.modelDialog.nameRenameHint")}
            </p>
          </label>
          <SuggestValues query={form.upstream_model.trim() || form.name} onApply={applySuggestion} />
          {suggestNote && (
            <div className="model-span-2 suggest-note" role="status">
              <span>{suggestNote}</span>
              <button type="button" className="linklike" onClick={() => setSuggestNote("")}>
                {t("admin.modelDialog.dismiss")}
              </button>
            </div>
          )}
          <label className="model-field">
            <span>{t("admin.modelDialog.priceIn")}{tag("input_price")}</span>
            <input
              value={form.input_price}
              inputMode="decimal"
              onChange={(e) => set("input_price", e.target.value)}
            />
          </label>
          <label className="model-field">
            <span>{t("admin.modelDialog.priceOut")}{tag("output_price")}</span>
            <input
              value={form.output_price}
              inputMode="decimal"
              onChange={(e) => set("output_price", e.target.value)}
            />
          </label>
          <label className="model-field">
            <span>{t("admin.modelDialog.priceCached")}{tag("cached_input_price")}</span>
            <input
              value={form.cached_input_price}
              inputMode="decimal"
              placeholder={t("admin.modelDialog.unknown")}
              aria-invalid={!cachedOk}
              onChange={(e) => set("cached_input_price", e.target.value)}
            />
            <p className="model-field-hint">
              {cachedOk
                ? t("admin.modelDialog.cachedHint")
                : t("admin.modelDialog.cachedInvalid")}
            </p>
          </label>
          <label className="model-field">
            <span>{t("admin.modelDialog.ctx")}{tag("context_window")}</span>
            <input
              value={form.context_window}
              inputMode="numeric"
              placeholder={t("admin.modelDialog.unknownF")}
              aria-invalid={!ctxValid}
              onChange={(e) => set("context_window", e.target.value.replace(/[^\d]/g, ""))}
            />
            <p className="model-field-hint">
              {ctxValid
                ? model?.context_window_effective && !model?.context_window
                  ? t("admin.modelDialog.ctxHintEstimated", { v: fmtNumber(model.context_window_effective) })
                  : t("admin.modelDialog.ctxHint")
                : t("admin.modelDialog.ctxInvalid", { min: fmtNumber(CTX_MIN), max: fmtNumber(CTX_MAX) })}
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
            {t("admin.modelDialog.isDefault")}
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.default_plan}
              onChange={(e) => set("default_plan", e.target.checked)}
            />
            {t("admin.modelDialog.defaultPlan")}
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.default_execute}
              onChange={(e) => set("default_execute", e.target.checked)}
            />
            {t("admin.modelDialog.defaultExecute")}
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.vision}
              onChange={(e) => set("vision", e.target.checked)}
            />
            {t("admin.modelDialog.vision")}{tag("vision")}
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
        {model && (
          <section className="admin-dsec">
            <h3>{t("admin.modelDialog.tools.heading")}</h3>
            <p className="model-field-hint">{t("admin.modelDialog.tools.hint")}</p>
            <div className="model-flags">
              <Button
                variant="secondary"
                size="compact"
                loading={!!toolTest.busy}
                disabled={
                  toolTest.busy ||
                  form.upstream_model !== model.upstream_model ||
                  form.provider_id !== (model.provider_id ?? "")
                }
                onClick={() => void runToolTest()}
              >
                {t("admin.modelDialog.tools.test")}
              </Button>
              <span role="status">
                {toolTest.error ??
                  (toolsOk === null
                    ? t("admin.modelDialog.tools.untested")
                    : t(toolsOk ? "admin.modelDialog.tools.ok" : "admin.modelDialog.tools.ignored"))}
              </span>
            </div>
          </section>
        )}
        <section className="admin-dsec">
        <h3>{t("admin.modelDialog.routingHeading")}</h3>
        <div className="model-form">
          <div className="model-field model-span-2">
            <span>{t("admin.modelDialog.levels")}{tag("reasoning_levels")}</span>
            <div className="model-flags">
              {REASONING_LEVELS.map((l) => (
                <label key={l}>
                  <input
                    type="checkbox"
                    checked={form.reasoning_levels.includes(l)}
                    onChange={(e) => toggleLevel(l, e.target.checked)}
                  />
                  {levelLabel(l)}
                </label>
              ))}
            </div>
            <p className="model-field-hint">
              {t("admin.modelDialog.levelsHint")}
            </p>
          </div>
          {QUALITY_AXES.map((ax) => (
            <div className="model-field" key={ax}>
              <span>{t("admin.modelDialog.quality", { axis: qualityLabel(ax) })}</span>
              <StarRating
                label={qualityLabel(ax)}
                value={form.quality[ax]}
                onChange={(v) =>
                  setForm((prev) => ({ ...prev, quality: { ...prev.quality, [ax]: v } }))
                }
              />
            </div>
          ))}
          <p className="model-field-hint model-span-2">
            {t("admin.modelDialog.qualityHint")}
          </p>
          <label className="model-field model-span-2">
            <span>{t("admin.modelDialog.deployment")}</span>
            <select
              value={form.deployment}
              onChange={(e) => set("deployment", e.target.value as Deployment)}
            >
              <option value="">{t("admin.modelDialog.deployAuto")}</option>
              <option value="local">{deploymentLabel("local")}</option>
              <option value="cloud">{deploymentLabel("cloud")}</option>
              <option value="private">{deploymentLabel("private")}</option>
            </select>
            <p className="model-field-hint">
              {form.deployment === ""
                ? model
                  ? t("admin.modelDialog.deployAutoNow", { what: deploymentLabel(model.deployment_effective) })
                  : selectedProvider
                    ? t("admin.modelDialog.deployAutoProv", { what: selectedProvider.local ? t("admin.modelDialog.deployLc.local") : t("admin.modelDialog.deployLc.cloud") })
                    : t("admin.modelDialog.deployAutoBare")
                : t("admin.modelDialog.deployFixed")}
            </p>
          </label>
        </div>
        <div className="model-flags">
          <label>
            <input
              type="checkbox"
              checked={form.routing_enabled}
              onChange={(e) => set("routing_enabled", e.target.checked)}
            />
            {t("admin.modelDialog.routingEnabled")}
          </label>
          <label>
            <input
              type="checkbox"
              checked={form.allow_fallback}
              onChange={(e) => set("allow_fallback", e.target.checked)}
            />
            {t("admin.modelDialog.allowFallback")}
          </label>
        </div>
        </section>
        {selectedProvider && (
          <p className="model-field-hint">
            {withStrong(t("admin.modelDialog.baseUrlFromProvider", { name: SPLIT }), selectedProvider.name)}
          </p>
        )}
      </Dialog>

      <ConfirmDialog
        open={confirmDelete}
        title={t("admin.modelDialog.deleteTitle")}
        message={t("admin.modelDialog.deleteMsg", { name: model?.name ?? "" })}
        confirmLabel={t("common.delete")}
        destructive
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(false)}
      />
    </>
  );
}
