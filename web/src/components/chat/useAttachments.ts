// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useState } from "react";
import { uploadToVault, ApiError } from "../../api";
import { fmtBytes, t } from "../../i18n";
import { MAX_UPLOAD_BYTES, type MsgAttachment, type PendingAttachment } from "./chatUtils";

/** Composer attachments: uploaded to the vault as soon as they are picked/pasted/dropped. */
export function useAttachments() {
  const [pending, setPending] = useState<PendingAttachment[]>([]);

  const add = useCallback((files: File[]) => {
    if (!files.length) return;
    const batch: PendingAttachment[] = files.map((f) => ({
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      name: f.name || "colado.png",
      size: f.size,
      mime: f.type || "application/octet-stream",
      progress: 0,
      preview: f.type.startsWith("image/") ? URL.createObjectURL(f) : undefined,
      error: f.size > MAX_UPLOAD_BYTES ? t("chat.att.tooBig", { size: fmtBytes(MAX_UPLOAD_BYTES) }) : undefined,
    }));
    setPending((prev) => [...prev, ...batch]);
    batch.forEach((item, i) => {
      if (item.error) return;
      const file = files[i];
      const named = file.name ? file : new File([file], item.name, { type: item.mime });
      uploadToVault([named], "uploads", (fr) =>
        setPending((prev) => prev.map((p) => (p.id === item.id ? { ...p, progress: fr } : p))),
      )
        .then((up) => {
          const path = up[0]?.path;
          setPending((prev) =>
            prev.map((p) =>
              p.id === item.id ? { ...p, progress: 1, path, error: path ? undefined : t("chat.att.failed") } : p,
            ),
          );
        })
        .catch((e) => {
          const msg = e instanceof ApiError && e.status === 413 ? t("chat.att.tooLarge") : t("chat.att.uploadFailed");
          setPending((prev) => prev.map((p) => (p.id === item.id ? { ...p, error: msg } : p)));
        });
    });
  }, []);

  const remove = useCallback((id: string) => {
    setPending((prev) => {
      const hit = prev.find((p) => p.id === id);
      if (hit?.preview) URL.revokeObjectURL(hit.preview);
      return prev.filter((p) => p.id !== id);
    });
  }, []);

  const clear = useCallback(() => {
    setPending((prev) => {
      prev.forEach((p) => p.preview && URL.revokeObjectURL(p.preview));
      return [];
    });
  }, []);

  const ready: MsgAttachment[] = pending
    .filter((p) => p.path && !p.error)
    .map((p) => ({ name: p.name, vaultPath: p.path!, mime: p.mime }));
  const uploading = pending.some((p) => !p.path && !p.error);

  return { pending, add, remove, clear, ready, uploading };
}

export type Attachments = ReturnType<typeof useAttachments>;
