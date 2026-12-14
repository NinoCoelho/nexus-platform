import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Dialog } from "../ui";
import { Button } from "../Button";
import { Input, Textarea } from "../Input";
import { COLOR_SET, COLOR_SOFT, COLOR_STRONG, ICON_SET, IconByName, type BotItem } from "./bots";

export type BotForm = { name: string; persona: string; icon: string; color: string };
const EMPTY: BotForm = { name: "", persona: "", icon: "Bot", color: COLOR_SET[1] };

/** Diálogo de criar/editar bot (nome, persona em markdown, ícone e cor). */
export function BotFormDialog({ open, bot, onClose, onSubmit }: {
  open: boolean;
  /** Bot em edição; null = criando. */
  bot: BotItem | null;
  onClose: () => void;
  onSubmit: (form: BotForm) => void;
}) {
  const [form, setForm] = useState<BotForm>(EMPTY);
  const [personaView, setPersonaView] = useState<"edit" | "preview">("edit");

  useEffect(() => {
    if (!open) return;
    if (bot) {
      setForm({ name: bot.name, persona: bot.persona, icon: bot.icon || "Sparkles", color: bot.color || COLOR_SET[0] });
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
        title={bot ? `Editar ${bot.name}` : "Novo bot"}
        onClose={onClose}
        actions={
          <>
            <Button variant="ghost" onClick={onClose}>Cancelar</Button>
            <Button variant="primary" onClick={() => onSubmit(form)} disabled={!form.name.trim()}>
              {bot ? "Salvar" : "Criar bot"}
            </Button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          <Input label="Nome do bot" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="ex.: Pesquisador" />
          <div>
            <span className="t-label-caps">Instruções (persona) — cole markdown e veja formatado</span>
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
                  Formatado
                </button>
              </div>
              {personaView === "edit" ? (
                <Textarea
                  rows={7}
                  value={form.persona}
                  onChange={(e) => setForm({ ...form, persona: e.target.value })}
                  onPaste={() => setTimeout(() => setPersonaView("preview"), 20)}
                  placeholder="ex.: ## Papel&#10;- cuidadoso com fontes&#10;- responde em pt-BR"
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
            <span className="t-label-caps">Avatar (ícone)</span>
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
            <span className="t-label-caps">Cor — forte</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_STRONG.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
            <span className="t-label-caps" style={{ display: "block", marginTop: 10 }}>Cor — suave</span>
            <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
              {COLOR_SOFT.map((c) => (
                <button
                  key={c}
                  onClick={() => setForm({ ...form, color: c })}
                  style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: form.color === c ? "2px solid var(--text)" : "1px solid rgb(0 0 0 / 0.15)", cursor: "pointer" }}
                  aria-label={`cor ${c}`}
                />
              ))}
            </div>
          </div>
        </div>
      </Dialog>
  );
}
