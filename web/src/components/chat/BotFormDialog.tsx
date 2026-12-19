// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Dialog } from "../ui";
import { Button } from "../Button";
import { Input, Textarea } from "../Input";
import { listModelCatalog, strategyLabel, type ModelCatalog } from "../../apiModels";
import { useT } from "../../i18n";
import { COLOR_SET, COLOR_SOFT, COLOR_STRONG, ICON_SET, IconByName, type BotItem } from "./bots";

export type BotForm = {
  name: string; persona: string; icon: string; color: string;
  description: string;
  /** "" = padrão da conta | "strategy:<id>" | nome do modelo. */
  model: string;
};
const EMPTY: BotForm = { name: "", persona: "", icon: "Bot", color: COLOR_SET[1], description: "", model: "" };

/** Diálogo de criar/editar bot (nome, persona em markdown, ícone e cor). */
export function BotFormDialog({ open, bot, onClose, onSubmit }: {
  open: boolean;
  /** Bot em edição; null = criando. */
  bot: BotItem | null;
  onClose: () => void;
  onSubmit: (form: BotForm) => void;
}) {
  const { t } = useT();
  const [form, setForm] = useState<BotForm>(EMPTY);
  const [personaView, setPersonaView] = useState<"edit" | "preview">("edit");
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const isMaster = bot?.id === "main";

  useEffect(() => {
    if (!open || catalog) return;
    listModelCatalog().then(setCatalog).catch(() => setCatalog({ strategies: [], models: [] }));
  }, [open, catalog]);

  useEffect(() => {
    if (!open) return;
    if (bot) {
      setForm({ name: bot.name, persona: bot.persona, icon: bot.icon || "Sparkles", color: bot.color || COLOR_SET[0], description: bot.description ?? "", model: bot.model ?? "" });
      setPersonaView(bot.persona.trim() ? "preview" : "edit");
    } else {
      setForm(EMPTY);
      setPersonaView("edit");
    }
  }, [open, bot]);

  return (
    <Dialog
        wide
        open={open}
        title={bot ? t("chat.botForm.edit", { name: bot.name }) : t("chat.switcher.newBotBtn")}
        onClose={onClose}
        actions={
          <>
            <Button variant="ghost" onClick={onClose}>{t("chat.botForm.cancel")}</Button>
            <Button variant="primary" onClick={() => onSubmit(form)} disabled={!form.name.trim()}>
              {bot ? t("chat.botForm.save") : t("chat.botForm.create")}
            </Button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          <Input label={t("chat.botForm.name")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={t("chat.botForm.namePh")} />
          {!isMaster && (
            <Input label={t("chat.botForm.desc")} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder={t("chat.botForm.descPh")} />
          )}
          {!isMaster && (
            <label className="bots-field">
              <span className="t-label-caps">{t("chat.botForm.modelStrategy")}</span>
              <select className="input" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })}>
                <option value="">{t("chat.botForm.accountDefault")}</option>
                {(catalog?.strategies ?? []).length > 0 && (
                  <optgroup label={t("chat.botForm.strategies")}>
                    {catalog!.strategies.map((id) => <option key={id} value={`strategy:${id}`}>{strategyLabel(id)}</option>)}
                  </optgroup>
                )}
                {(catalog?.models ?? []).length > 0 && (
                  <optgroup label={t("chat.botForm.models")}>
                    {catalog!.models.map((m) => <option key={m.name} value={m.name}>{m.name}</option>)}
                  </optgroup>
                )}
                {form.model && !form.model.startsWith("strategy:") && !catalog?.models.some((m) => m.name === form.model) && (
                  <option value={form.model}>{form.model}</option>
                )}
              </select>
            </label>
          )}
          {bot?.vault_path && (
            <p className="muted" style={{ margin: 0, fontSize: "var(--text-xs)" }}>
              {t("chat.botForm.vaultFolder")} <code>{bot.vault_path}</code>
            </p>
          )}
          <div>
            <span className="t-label-caps">{t("chat.botForm.persona")}</span>
            <div className="persona-editor">
              <div className="tabs" style={{ padding: "var(--space-1) var(--space-2) 0" }}>
                <button
                  className={`tab ${personaView === "edit" ? "active" : ""}`}
                  onClick={() => setPersonaView("edit")}
                >
                  Markdown
                </button>
                <button
                  className={`tab ${personaView === "preview" ? "active" : ""}`}
                  onClick={() => setPersonaView("preview")}
                >
                  {t("chat.botForm.formatted")}
                </button>
              </div>
              {personaView === "edit" ? (
                <Textarea
                  rows={7}
                  value={form.persona}
                  onChange={(e) => setForm({ ...form, persona: e.target.value })}
                  onPaste={() => setTimeout(() => setPersonaView("preview"), 20)}
                  placeholder={t("chat.botForm.personaPh")}
                  className="persona-edit-area"
                />
              ) : (
                <div className="persona-preview md">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{form.persona}</ReactMarkdown>
                </div>
              )}
            </div>
          </div>
          <div>
            <span className="t-label-caps">{t("chat.botForm.avatar")}</span>
            <div className="icon-picker">
              {ICON_SET.map((n) => (
                <button
                  key={n}
                  className={`icon-pick ${form.icon === n ? "active" : ""}`}
                  onClick={() => setForm({ ...form, icon: n })}
                  title={n}
                >
                  <IconByName name={n} size={18} />
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="t-label-caps">{t("chat.botForm.colorStrong")}</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_STRONG.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={t("chat.botForm.colorAria", { c })}
                />
              ))}
            </div>
            <span className="t-label-caps" style={{ display: "block", marginTop: 10 }}>{t("chat.botForm.colorSoft")}</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_SOFT.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={t("chat.botForm.colorAria", { c })}
                />
              ))}
            </div>
          </div>
        </div>
      </Dialog>
  );
}
