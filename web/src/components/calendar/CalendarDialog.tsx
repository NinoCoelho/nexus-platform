// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
import { CAL_COLORS, colorLabel, colorVar } from "./colors";

interface Props {
  /** Presente ao editar; ausente ao criar. */
  existing?: { path: string; title: string };
  colorToken: string;
  onSave: (v: { title: string; color: string }) => void;
  onDelete?: () => void;
  onClose: () => void;
}

export default function CalendarDialog({ existing, colorToken, onSave, onDelete, onClose }: Props) {
  const { t } = useT();
  const [title, setTitle] = useState(existing?.title ?? "");
  const [color, setColor] = useState(colorToken);
  const ok = title.trim() !== "";
  return (
    <Dialog
      open
      title={existing ? t("calendar.dialog.edit") : t("calendar.dialog.new")}
      onClose={onClose}
      actions={
        <>
          {existing && onDelete && (
            <Button variant="destructive" onClick={onDelete} style={{ marginRight: "auto" }}>{t("calendar.action.delete")}</Button>
          )}
          <Button variant="ghost" onClick={onClose}>{t("calendar.action.cancel")}</Button>
          <Button variant="primary" disabled={!ok} onClick={() => onSave({ title: title.trim(), color })}>
            {existing ? t("calendar.action.save") : t("calendar.action.create")}
          </Button>
        </>
      }
    >
      <div className="calx-form">
        <Input
          aria-label={t("calendar.dialog.nameAria")}
          placeholder={t("calendar.dialog.namePlaceholder")}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && ok) onSave({ title: title.trim(), color }); }}
        />
        <div className="calx-field">
          <span>{t("calendar.dialog.color")}</span>
          <div className="calx-swatches" role="radiogroup" aria-label={t("calendar.dialog.colorAria")}>
            {CAL_COLORS.map((c) => (
              <button
                key={c.token}
                type="button"
                role="radio"
                aria-checked={color === c.token}
                aria-label={colorLabel(c.token)}
                title={colorLabel(c.token)}
                className={`calx-swatch${color === c.token ? " on" : ""}`}
                style={{ background: colorVar(c.token) }}
                onClick={() => setColor(c.token)}
              />
            ))}
          </div>
        </div>
        {existing && <p className="calx-hint">{t("calendar.dialog.fileHint", { path: existing.path })}</p>}
      </div>
    </Dialog>
  );
}
