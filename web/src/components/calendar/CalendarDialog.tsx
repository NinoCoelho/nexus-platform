import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { CAL_COLORS, colorVar } from "./colors";

interface Props {
  /** Presente ao editar; ausente ao criar. */
  existing?: { path: string; title: string };
  colorToken: string;
  onSave: (v: { title: string; color: string }) => void;
  onDelete?: () => void;
  onClose: () => void;
}

export default function CalendarDialog({ existing, colorToken, onSave, onDelete, onClose }: Props) {
  const [title, setTitle] = useState(existing?.title ?? "");
  const [color, setColor] = useState(colorToken);
  const ok = title.trim() !== "";
  return (
    <Dialog
      open
      title={existing ? "Editar calendário" : "Novo calendário"}
      onClose={onClose}
      actions={
        <>
          {existing && onDelete && (
            <Button variant="destructive" onClick={onDelete} style={{ marginRight: "auto" }}>Excluir</Button>
          )}
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" disabled={!ok} onClick={() => onSave({ title: title.trim(), color })}>
            {existing ? "Salvar" : "Criar"}
          </Button>
        </>
      }
    >
      <div className="calx-form">
        <Input
          aria-label="nome do calendário"
          placeholder="Nome do calendário"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && ok) onSave({ title: title.trim(), color }); }}
        />
        <div className="calx-field">
          <span>Cor</span>
          <div className="calx-swatches" role="radiogroup" aria-label="cor">
            {CAL_COLORS.map((c) => (
              <button
                key={c.token}
                type="button"
                role="radio"
                aria-checked={color === c.token}
                aria-label={c.label}
                title={c.label}
                className={`calx-swatch${color === c.token ? " on" : ""}`}
                style={{ background: colorVar(c.token) }}
                onClick={() => setColor(c.token)}
              />
            ))}
          </div>
        </div>
        {existing && <p className="calx-hint">Arquivo: {existing.path}. A cor fica guardada neste navegador.</p>}
      </div>
    </Dialog>
  );
}
