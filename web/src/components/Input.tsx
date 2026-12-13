import { type InputHTMLAttributes, forwardRef, useId } from "react";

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
