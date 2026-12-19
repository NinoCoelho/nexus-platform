// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Cliente do catálogo de skills (publicar / clonar / promover).

import { api } from "../../api";

export type CatalogItem = {
  name: string;
  description: string;
  owner_id: string;
  version: number;
  tier: "community" | "org";
  status: "published" | "withdrawn";
  requires_keys: string[];
  published_at?: string;
  /** Só na listagem do admin. */
  groups?: string[];
};

export type CatalogUpdate = { skill: string; origin_name: string; origin_version: number; latest_version: number };

export type CredentialDecision = {
  key: string;
  mode: "promote" | "user";
  source: "publisher" | "value";
  value?: string;
};

const enc = encodeURIComponent;

export const catalogApi = {
  list: () => api<CatalogItem[]>("GET", "/api/catalog"),
  updates: () => api<CatalogUpdate[]>("GET", "/api/catalog/updates"),
  publish: (skill: string) =>
    api<{ name: string; version: number; requires_keys: string[] }>("POST", "/api/catalog/publish", { skill }),
  clone: (name: string, overwrite = false) =>
    api<{ name: string; version: number; credentials_needed: string[] }>(
      "POST",
      `/api/catalog/${enc(name)}/clone`,
      { overwrite },
    ),
  withdraw: (name: string) => api<void>("DELETE", `/api/catalog/${enc(name)}`),
  // admin
  adminList: () => api<CatalogItem[]>("GET", "/admin/catalog"),
  promote: (name: string, groups: string[], credentials: CredentialDecision[]) =>
    api("POST", `/admin/catalog/${enc(name)}/promote`, { groups, credentials }),
  setAccess: (name: string, groups: string[]) => api("PUT", `/admin/catalog/${enc(name)}/access`, { groups }),
  demote: (name: string, removeCredentials: boolean) =>
    api("POST", `/admin/catalog/${enc(name)}/demote?remove_credentials=${removeCredentials}`),
};
