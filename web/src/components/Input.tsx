// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import {
  type InputHTMLAttributes,
  type TextareaHTMLAttributes,
  forwardRef,
  useId,
} from "react";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  help?: string;
  error?: string;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { label, help, error, className = "", id, ...rest },
  ref,
) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const input = (
    <input
      ref={ref}
      id={inputId}
      className={`input ${error ? "invalid" : ""} ${className}`}
      aria-invalid={error ? true : undefined}
      aria-describedby={error || help ? `${inputId}-desc` : undefined}
      {...rest}
    />
  );
  if (!label && !help && !error) return input;
  return (
    <div className="field">
      {label && <label htmlFor={inputId}>{label}</label>}
      {input}
      {(error || help) && (
        <span id={`${inputId}-desc`} className={error ? "error-text" : "help"}>
          {error || help}
        </span>
      )}
    </div>
  );
});

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  help?: string;
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { label, help, className = "", id, rows = 6, ...rest },
  ref,
) {
  const autoId = useId();
  const tid = id ?? autoId;
  const el = (
    <textarea
      ref={ref}
      id={tid}
      rows={rows}
      className={`input ${className}`}
      style={{ height: "auto", minHeight: 120 }}
      {...rest}
    />
  );
  if (!label && !help) return el;
  return (
    <div className="field">
      {label && <label htmlFor={tid}>{label}</label>}
      {el}
      {help && <span className="help">{help}</span>}
    </div>
  );
});
