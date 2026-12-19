// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { ApiError } from "../api";
import { hasKey, t } from "./t";
import type { AnyKey, Key } from "./dict";

/** Texto de erro para a tela: `code` do servidor → `err.<code>` traduzido; senão o
 * `detail`/`message` que veio; senão genérico. Nunca casar por texto de mensagem. */
export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const body = (e.body ?? {}) as Record<string, unknown>;
    const detail = body.detail;
    const proxy = body.error as { code?: string; message?: string } | undefined;
    const d = (detail && typeof detail === "object" ? detail : {}) as Record<string, unknown>;
    const code = String(body.code ?? d.code ?? proxy?.code ?? "");
    const params = ((body.params ?? d.params) ?? {}) as Record<string, string | number>;
    if (code && hasKey(`err.${code}`)) return t(`err.${code}` as AnyKey, params);
    if (typeof detail === "string" && detail) return detail;
    if (typeof d.reason === "string" && d.reason) return d.reason;
    if (proxy?.message) return proxy.message;
    return t("err.http" as Key, { status: e.status });
  }
  if (e instanceof Error && e.message) return e.message;
  return t("err.unknown" as Key);
}

/** Frame `error` do stream do chat: `reason` conhecido vira texto traduzido; senão `detail`. */
export function frameErrorMessage(obj: Record<string, unknown>): string {
  if (obj.reason === "length") return t(obj.tool_cut ? "err.length_tool_cut" : "err.length");
  if (typeof obj.detail === "string" && obj.detail) return obj.detail;
  return t("err.no_response");
}
