// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Permalinks to vault files and folders: `<origin>/#/vault/<path>`. A trailing slash
 *  means a folder. `Shared/<name>/…` is the same path for every member, so one link
 *  works for the whole team. The link carries no access: the vault API still decides. */

const PREFIX = "#/vault/";
const KEY = "nxp-vault-link";

export function vaultLinkFor(origin: string, path: string): string {
  return `${origin}/${PREFIX}${path.split("/").map(encodeURIComponent).join("/")}`;
}

export function vaultPathFromHash(hash: string): string | null {
  if (!hash.startsWith(PREFIX)) return null;
  try {
    return decodeURIComponent(hash.slice(PREFIX.length)) || null;
  } catch {
    return null; // truncated or hand-edited %xx
  }
}

/** Keeps the target across the sign-in redirects (the identity provider drops the hash). */
export function stashVaultLink(): void {
  const path = vaultPathFromHash(window.location.hash);
  if (!path) return;
  sessionStorage.setItem(KEY, path);
  window.history.replaceState({}, "", window.location.pathname + window.location.search);
}

export function takeVaultLink(): string | null {
  const path = sessionStorage.getItem(KEY);
  sessionStorage.removeItem(KEY);
  return path;
}
