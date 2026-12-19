// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Composer attachments: uploaded to the vault as soon as they are picked,
// pasted or dropped; the chat body then references them by vault path.
// Port of web/src/components/chat/useAttachments.ts (same 32 MiB limit).

export const MAX_UPLOAD_BYTES = 32 * 1024 * 1024;

export function humanSize(n) {
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

/** Ready attachments → the `attachments` field of POST /chat/stream. */
export function attachmentsPayload(list) {
  return list
    .filter((a) => a.path && !a.error)
    .map((a) => ({ vault_path: a.path, mime_type: a.mime }));
}

/** History content: a string, or parts [{kind:"text",text}|{vault_path,mime_type}]. */
export function splitContent(raw) {
  if (typeof raw === "string") return { text: raw, attachments: [] };
  if (!Array.isArray(raw)) return { text: "", attachments: [] };
  const texts = [];
  const attachments = [];
  for (const part of raw) {
    if (part && part.kind === "text" && typeof part.text === "string") texts.push(part.text);
    else if (part && typeof part.vault_path === "string" && part.vault_path) {
      attachments.push({ name: part.vault_path.split("/").pop() || part.vault_path, path: part.vault_path });
    }
  }
  return { text: texts.join("\n\n"), attachments };
}

/** Uploads one file via `client.raw`; resolves to the vault path. Throws
 * Error(code) with code "too_large" | "failed". */
export async function uploadFile(client, file, name) {
  const form = new FormData();
  form.append("files", file, name || file.name);
  form.append("path", "uploads");
  const res = await client.raw("/vault/upload", { method: "POST", body: form });
  if (res.status === 413) throw new Error("too_large");
  if (!res.ok) throw new Error("failed");
  const body = await res.json().catch(() => ({}));
  const path = body && body.uploaded && body.uploaded[0] && body.uploaded[0].path;
  if (!path) throw new Error("failed");
  return path;
}
