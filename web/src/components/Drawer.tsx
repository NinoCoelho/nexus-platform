// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { type ReactNode, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { useT } from "../i18n";

interface DrawerProps {
  open: boolean;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  /** Panel beside the content (no blocking backdrop): the canvas stays clickable. */
  modeless?: boolean;
  width?: number;
}

/** Right side panel. `modeless` = anchored in the parent container (editor), otherwise overlays the screen. */
export function Drawer({ open, title, onClose, children, footer, modeless = false, width = 420 }: DrawerProps) {
  const { t } = useT();
  const ref = useRef<HTMLElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && ref.current?.contains(document.activeElement)) onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  if (!open) return null;
  const panel = (
    <aside
      ref={ref}
      className={`drawer ${modeless ? "drawer-modeless" : ""}`}
      style={{ width }}
      role={modeless ? "complementary" : "dialog"}
      aria-label={typeof title === "string" ? title : undefined}
      aria-modal={modeless ? undefined : true}
    >
      <header className="drawer-head">
        <div className="drawer-title">{title}</div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label={t("workflows.ed.close")}>×</button>
      </header>
      <div className="drawer-body">{children}</div>
      {footer && <footer className="drawer-foot">{footer}</footer>}
    </aside>
  );
  if (modeless) return panel;
  return createPortal(
    <div className="drawer-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>{panel}</div>,
    document.body,
  );
}
