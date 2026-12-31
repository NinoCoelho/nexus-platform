// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ConfirmDialog } from "../components/ui";

export interface ConfirmOptions {
  title: string;
  /** Name the item and say whether it can be undone. */
  message: string;
  confirmLabel?: string;
  /** Default true: this hook exists for destructive actions. */
  destructive?: boolean;
}

/** `if (!(await confirm({...}))) return;` — render the returned element once in the component. */
export function useConfirm(): [(options: ConfirmOptions) => Promise<boolean>, ReactNode] {
  const [options, setOptions] = useState<ConfirmOptions | null>(null);
  const resolver = useRef<(ok: boolean) => void>(undefined);

  const settle = useCallback((ok: boolean) => {
    resolver.current?.(ok);
    resolver.current = undefined;
    setOptions(null);
  }, []);
  // Unmounting with a question open answers "no".
  useEffect(() => () => resolver.current?.(false), []);

  const confirm = useCallback((next: ConfirmOptions) => new Promise<boolean>((resolve) => {
    resolver.current?.(false);
    resolver.current = resolve;
    setOptions(next);
  }), []);

  const element = (
    <ConfirmDialog
      open={options !== null}
      title={options?.title ?? ""}
      message={options?.message ?? ""}
      confirmLabel={options?.confirmLabel}
      destructive={options?.destructive ?? true}
      onConfirm={() => settle(true)}
      onClose={() => settle(false)}
    />
  );
  return [confirm, element];
}
