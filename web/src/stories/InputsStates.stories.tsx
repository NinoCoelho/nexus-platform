// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { Meta, StoryObj } from "@storybook/react";
import { Input } from "../components/Input";
import { Badge, EmptyState, Skeleton } from "../components/ui";

const meta: Meta = { title: "Primitives/Inputs & States" };
export default meta;

export const InputStates: StoryObj = {
  render: () => (
    <div style={{ display: "grid", gap: 16, maxWidth: 360 }}>
      <Input label="Email" placeholder="voce@empresa.com" />
      <Input label="Com ajuda" help="Usamos esse email para convites." placeholder="voce@empresa.com" />
      <Input label="Com erro" error="Email inválido" defaultValue="foo@" />
      <Input label="Desabilitado" disabled placeholder="desabilitado" />
    </div>
  ),
};

export const Badges: StoryObj = {
  render: () => (
    <div style={{ display: "flex", gap: 8 }}>
      <Badge>default</Badge>
      <Badge tone="success">success</Badge>
      <Badge tone="warning">warning</Badge>
      <Badge tone="danger">danger</Badge>
      <Badge tone="accent">accent</Badge>
    </div>
  ),
};

export const Skeletons: StoryObj = {
  render: () => (
    <div style={{ display: "grid", gap: 8, maxWidth: 420 }}>
      <Skeleton style={{ height: 20, width: "40%" }} />
      <Skeleton style={{ height: 20, width: "80%" }} />
      <Skeleton style={{ height: 20, width: "60%" }} />
    </div>
  ),
};

export const Empty: StoryObj = {
  render: () => (
    <EmptyState message="Nenhum arquivo no vault ainda." action={{ label: "Criar primeiro arquivo", onClick: () => {} }} />
  ),
};
