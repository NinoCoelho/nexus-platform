// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Gateway people/group directory for the Collaboration screens (open to every active user,
// unlike the dashboards directory which needs `can_dashboards`).

import { appFetch } from "../apps/http";

async function get<T>(kind: "groups" | "users", q: string, limit: number): Promise<T> {
  const res = await appFetch(`/directory/collab/${kind}?q=${encodeURIComponent(q)}&limit=${limit}`);
  if (!res.ok) throw new Error(String(res.status));
  return (await res.json()) as T;
}

export const peopleApi = {
  groups: () => get<{ groups: { id: string; name: string }[] }>("groups", "", 200).then((r) => r.groups),
  users: (q: string) =>
    get<{ users: { id: string; display_name?: string | null; email?: string | null }[] }>("users", q, 20).then((r) => r.users),
};
