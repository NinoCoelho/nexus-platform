// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Wide dialog to create/edit a provider (base URL + API key +
// local/private flag + legacy env var fallback).
//
// The key never comes back from the server: GET only returns has_key and there is
// no pre-population here — "key configured ✓" + "Replace" reveal the
// secret field. On write, absent/null api_key leaves the existing key unchanged and
// "" removes it (explained in the field help). The value is stored encrypted
// (Fernet) on the server and only leaves it to call the provider from inside.
// Deleting a provider with linked models fails 409 provider_in_use — the
// reason shows in the dialog local banner.
//
// A "Claude Code" provider has no URL or key: it runs the CLI installed on the gateway
// host, so the dialog shows its install/sign-in state instead of those fields.

import { useEffect, useState } from "react";
import { useT } from "../../i18n";
import { ConfirmDialog, Dialog } from "../ui";
import { Button } from "../Button";
import {
  createProvider,
  deleteProvider,
  describeModelError,
  describeProbeError,
  getClaudeCodeStatus,
  patchProvider,
  probeProviderModels,
  strategyLabel,
  type ClaudeCodeStatus,
  type ProviderKind,
  type ProviderRow,
  type ProviderWrite,
} from "../../apiModels";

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

// Same patterns the server accepts — validated locally for immediate
// feedback, but the final reason for any error comes from the backend.
const NAME_MAX = 100;
const ENV_RE = /^[A-Z][A-Z0-9_]*$/;
const URL_RE = /^https?:\/\/\S+/;

type FormState = {
  kind: ProviderKind;
  name: string;
  base_url: string;
  api_key_env: string;
  local: boolean;
  enabled: boolean;
};

function formFrom(row: ProviderRow | null): FormState {
  return {
    kind: row?.kind ?? "openai_compat",
    name: row?.name ?? "",
    base_url: row?.base_url ?? "",
    api_key_env: row?.api_key_env ?? "",
    local: row?.local ?? false,
    enabled: row?.enabled ?? true,
  };
}

/** Intent on the stored key: keep, replace (typed field)
 * or remove — remove is an EXPLICIT action, never "empty field + save". */
type KeyMode = "keep" | "replace" | "remove";

function ClaudeCodeState() {
  const { t } = useT();
  const [status, setStatus] = useState<ClaudeCodeStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    setStatus(null);
    setFailed(false);
    getClaudeCodeStatus().then(
      (s) => live && setStatus(s),
      () => live && setFailed(true),
    );
    return () => {
      live = false;
    };
  }, [attempt]);

  let text = t("admin.claudeCode.checking");
  if (failed) text = t("admin.claudeCode.statusError");
  else if (status && !status.installed) text = t("admin.claudeCode.notInstalled");
  else if (status && !status.logged_in) text = t("admin.claudeCode.notSignedIn");
  else if (status) text = t("admin.claudeCode.ready", { version: status.version ?? "?" });
  const ready = status?.installed === true && status.logged_in;

  return (
    <div className="model-field model-span-2">
      <span>{t("admin.claudeCode.state")}</span>
      <div className="provider-key-row">
        <span
          className={status || failed ? `provider-test-result ${ready ? "ok" : "fail"}` : "muted"}
          role="status"
        >
          {text}
        </span>
        {!ready && (status || failed) && (
          <Button variant="secondary" size="compact" onClick={() => setAttempt((n) => n + 1)}>
            {t("admin.claudeCode.recheck")}
          </Button>
        )}
      </div>
      <p className="model-field-hint">{t("admin.claudeCode.hint")}</p>
    </div>
  );
}

/** Builds the write body with the server key semantics (absent =
 * unchanged, "" = remove, value = encrypt and store): only sends api_key when
 * something was typed, or "" when the admin chose "Remove key". The typed
 * value goes exactly as is (no trim). */
function payloadOf(form: FormState, apiKey: string, keyMode: KeyMode, editing: boolean): ProviderWrite {
  const body: ProviderWrite = {
    name: form.name.trim(),
    base_url: form.base_url.trim(),
    api_key_env: form.api_key_env.trim(),
    local: form.local,
    enabled: form.enabled,
  };
  if (form.kind === "claude_code") {
    // The server owns the URL and refuses a key; kind is fixed at creation.
    return { ...body, base_url: undefined, api_key_env: undefined, local: false, ...(editing ? {} : { kind: form.kind }) };
  }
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
  /** Selected row — null = create. */
  provider: ProviderRow | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useT();
  const editing = provider !== null;
  const [form, setForm] = useState<FormState>(() => formFrom(provider));
  // Secret field state — never pre-populated: the server does not return the
  // key (only has_key) and there is no way or reason to rebuild it here.
  const [apiKey, setApiKey] = useState("");
  const [keyMode, setKeyMode] = useState<KeyMode>("keep");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // "Test connection": server-side probe with the provider ALREADY SAVED key.
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  // Re-syncs when the dialog opens for another provider (or for creation).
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
  const isClaude = form.kind === "claude_code";
  const urlOk = isClaude || URL_RE.test(form.base_url.trim());
  // Env var became a legacy fallback — empty is valid (the configured key or the
  // absence of auth on local providers covers the rest).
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
      const body = payloadOf(form, apiKey, keyMode, editing);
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
      // Typical 409: provider_in_use — models still linked to it.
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
          {isClaude ? t("admin.claudeCode.intro") : t("admin.providerDialog.intro")}
        </p>
        <div className="model-form">
          <label className="model-field">
            <span>{t("admin.claudeCode.kind")}</span>
            <select
              value={form.kind}
              disabled={editing}
              onChange={(e) => {
                const kind = e.target.value as ProviderKind;
                setForm((prev) => ({
                  ...prev,
                  kind,
                  name: kind === "claude_code" && !prev.name.trim() ? "Claude Code" : prev.name,
                }));
              }}
            >
              <option value="openai_compat">{t("admin.claudeCode.kindApi")}</option>
              <option value="claude_code">Claude Code</option>
            </select>
          </label>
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
          {isClaude && <ClaudeCodeState />}
          {!isClaude && (
          <>
          {/* div, not label: with buttons inside, clicking the label would trigger
              the first button (button is "labelable"). */}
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
          </>
          )}
        </div>
        <div className="model-flags">
          {!isClaude && (
            <label>
              <input
                type="checkbox"
                checked={form.local}
                onChange={(e) => set("local", e.target.checked)}
              />
              {t("admin.providerDialog.local")}
            </label>
          )}
          <label>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set("enabled", e.target.checked)}
            />
            {t("admin.providerDialog.enabled")}
          </label>
        </div>
        {!isClaude && (
          <p className="model-field-hint">
            {withStrong(t("admin.providerDialog.localHint", { strategy: SPLIT }), strategyLabel("local"))}
          </p>
        )}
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
