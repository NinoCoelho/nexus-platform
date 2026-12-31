// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { type HTMLAttributes, type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button } from "./Button";
import { useT } from "../i18n";

export function Card({
  interactive = false,
  className = "",
  children,
  ...rest
}: HTMLAttributes<HTMLDivElement> & { interactive?: boolean }) {
  return (
    <div className={`card ${interactive ? "interactive" : ""} ${className}`} {...rest}>
      {children}
    </div>
  );
}

export function Badge({
  tone,
  children,
}: {
  tone?: "success" | "warning" | "danger" | "accent";
  children: ReactNode;
}) {
  return <span className={`badge ${tone ?? ""}`}>{children}</span>;
}

export function Skeleton({ style }: { style?: React.CSSProperties }) {
  return <div className="skeleton" style={style} aria-hidden />;
}

export function EmptyState({
  message,
  action,
}: {
  message: string;
  action?: { label: string; onClick: () => void };
}) {
  return (
    <div className="empty">
      <p>{message}</p>
      {action && (
        <button className="btn btn-secondary compact" onClick={action.onClick}>
          {action.label}
        </button>
      )}
    </div>
  );
}

interface DialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  actions?: ReactNode;
  wide?: boolean;
  /** false: Esc and clicking the backdrop do not close (confirmations that block the agent). */
  dismissible?: boolean;
}

// Open dialogs, oldest first: only the last one reacts to Escape.
const dialogStack: symbol[] = [];

export function Dialog({ open, title, onClose, children, actions, wide = false, dismissible = true }: DialogProps) {
  const ref = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const dismissibleRef = useRef(dismissible);
  dismissibleRef.current = dismissible;

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const node = ref.current;
    node?.querySelector<HTMLElement>("button, input, [tabindex]")?.focus();
    const self = Symbol("dialog");
    dialogStack.push(self);
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || dialogStack[dialogStack.length - 1] !== self) return;
      // React may flush the close before the next listener runs: stop here.
      e.stopImmediatePropagation();
      if (dismissibleRef.current) onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      dialogStack.splice(dialogStack.indexOf(self), 1);
      previous?.focus();
    };
    // deps [open] on purpose: onClose changes on every parent render — handler in
    // a ref avoids re-running the effect (which stole focus on every typed key)
  }, [open]);

  if (!open) return null;
  return createPortal(
    <div className="dialog-backdrop" onMouseDown={(e) => dismissible && e.target === e.currentTarget && onClose()}>
      <div className={`dialog ${wide ? "dialog-wide" : ""}`} ref={ref} role="dialog" aria-modal aria-label={title}>
        <h2>{title}</h2>
        {children}
        {actions && <div className="dialog-actions">{actions}</div>}
      </div>
    </div>,
    document.body,
  );
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  destructive = false,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  destructive?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const { t } = useT();
  return (
    <Dialog
      open={open}
      title={title}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            variant={destructive ? "destructive" : "primary"}
            onClick={() => {
              onConfirm();
              onClose();
            }}
          >
            {confirmLabel ?? t("common.confirm")}
          </Button>
        </>
      }
    >
      <p style={{ margin: 0, whiteSpace: "pre-line" }}>{message}</p>
    </Dialog>
  );
}

/* ---- Toast ---------------------------------------------------------- */

export type ToastAction = { label: string; onClick: () => void };
type ToastItem = { id: number; message: string; tone?: "success" | "error"; action?: ToastAction };
type ToastFn = (message: string, tone?: "success" | "error", action?: ToastAction) => void;

let pushToast: ToastFn | null = null;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);

  useEffect(() => {
    pushToast = (message, tone, action) => {
      const id = Date.now() + Math.random();
      setItems((prev) => [...prev, { id, message, tone, action }]);
      setTimeout(() => setItems((prev) => prev.filter((t) => t.id !== id)), action ? 8000 : 4000);
    };
    return () => {
      pushToast = null;
    };
  }, []);

  return (
    <>
      {children}
      {createPortal(
        <div className="toast-viewport">
          {items.map((t) => (
            <div key={t.id} className={`toast ${t.tone ?? ""}`} role="status">
              {t.message}
              {t.action && (
                <button
                  type="button"
                  className="toast-action"
                  onClick={() => { t.action?.onClick(); setItems((prev) => prev.filter((x) => x.id !== t.id)); }}
                >
                  {t.action.label}
                </button>
              )}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

export function toast(message: string, tone?: "success" | "error", action?: ToastAction) {
  pushToast?.(message, tone, action);
}
