// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Transfers that the JSON client (`api`) does not cover: multipart upload and file downloads. */
import { ApiError, getToken } from "../../api";

const authHeader = (): Record<string, string> => {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
};

/** XHR, like uploadToVault: backups are large and fetch has no upload progress. */
export function uploadBackup(
  base: string,
  archive: File,
  meta: File,
  onProgress: (fraction: number) => void,
): Promise<{ upload: string; backup_id: string }> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("archive", archive, archive.name);
    form.append("meta", meta, meta.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${base}/upload`);
    for (const [k, v] of Object.entries(authHeader())) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new ApiError(0, "network error"));
    xhr.onload = () => {
      let body: unknown = xhr.responseText;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* raw text */
      }
      if (xhr.status < 200 || xhr.status >= 300) reject(new ApiError(xhr.status, body));
      else resolve(body as { upload: string; backup_id: string });
    };
    xhr.send(form);
  });
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type SavePicker = (o: { suggestedName: string }) => Promise<{ createWritable(): Promise<WritableStream> }>;

/** Archive + `.meta.json`, both needed to restore from an upload. Where the browser allows it,
 * the archive is streamed to disk instead of being held in memory. */
export async function downloadBackup(destId: string, backupId: string, password: string): Promise<void> {
  const base = `/admin/backup/destinations/${destId}/backups/${backupId}`;
  const name = `${backupId}.tar.gz.age`;
  const picker = (window as unknown as { showSaveFilePicker?: SavePicker }).showSaveFilePicker;
  // must be the first await: the picker needs the click that got us here
  const handle = picker ? await picker({ suggestedName: name }) : null;
  const resp = await fetch(`${base}/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeader() },
    body: JSON.stringify({ password }),
  });
  if (!resp.ok) {
    const text = await resp.text();
    let body: unknown = text;
    try {
      body = JSON.parse(text);
    } catch {
      /* raw text */
    }
    throw new ApiError(resp.status, body);
  }
  if (handle && resp.body) await resp.body.pipeTo(await handle.createWritable());
  else saveBlob(await resp.blob(), name);
  const meta = await fetch(`${base}/meta`, { headers: authHeader() });
  if (!meta.ok) throw new ApiError(meta.status, await meta.text());
  saveBlob(await meta.blob(), `${backupId}.meta.json`);
}
