// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect } from "react";
import type { Decorator, Meta, StoryObj } from "@storybook/react";

import { SettingsDialog } from "../components/SettingsDialog";

type Cred = { id: string; name: string; kind: string; origin: string };
type Skill = { name: string; enabled: boolean };

/** Credenciais/skills fixas que o diálogo busca ao abrir. */
type ApiFixture = { creds: Cred[]; skills: Skill[] };

const EMPTY_API: ApiFixture = { creds: [], skills: [] };

const POPULATED_API: ApiFixture = {
  creds: [
    { id: "cred-jira", name: "jira-token", kind: "api-key", origin: "user" },
    { id: "cred-github", name: "github-org-key", kind: "token", origin: "org" },
  ],
  skills: [
    { name: "jira-sync", enabled: true },
    { name: "git-helper", enabled: false },
  ],
};

const REAL_FETCH = window.fetch;

function installApiMock({ creds, skills }: ApiFixture): void {
  window.fetch = (async (input: RequestInfo | URL) => {
    const path =
      typeof input === "string" ? input : input instanceof URL ? input.pathname : input.url;
    const payload = path.startsWith("/api/skills")
      ? { skills }
      : path.startsWith("/api/credentials")
        ? creds
        : undefined;
    if (payload === undefined) {
      // Mutações (POST/PUT/DELETE): ok genérico — o diálogo atualiza no estado local.
      return new Response("{}", { status: 200 });
    }
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
}

/**
 * Mocka global.fetch para o diálogo buscar dados sem backend. Instala na
 * renderização (não em useEffect): efeitos de filho rodam antes dos do pai,
 * então o fetch do diálogo dispararia antes de um mock instalado em efeito.
 */
const withApi: Decorator = (Story, { parameters }) => {
  const { api = EMPTY_API } = parameters as { api?: ApiFixture };
  installApiMock(api);
  useEffect(() => () => {
    window.fetch = REAL_FETCH;
  }, []);
  return <Story />;
};

const meta: Meta<typeof SettingsDialog> = {
  title: "Components/SettingsDialog",
  component: SettingsDialog,
  decorators: [withApi],
};

export default meta;

export const Empty: StoryObj = {
  args: { open: true, onClose: () => {} },
  parameters: { api: EMPTY_API },
};

export const WithData: StoryObj = {
  args: { open: true, onClose: () => {} },
  parameters: { api: POPULATED_API },
};
