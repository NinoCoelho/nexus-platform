// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pieces shared by the admin setup wizards (Entra ID, SharePoint).

import { useT } from "../../i18n";
import { Button } from "../Button";
import { toast } from "../ui";

export type Check = { id: string; status: "ok" | "warn" | "fail" | "skip"; hint: string; detail: string };
export type Badge = "pending" | "ok" | "warn" | "fail";

export const worst = (cs: (Check | undefined)[]): Badge => {
  const list = cs.filter(Boolean) as Check[];
  if (list.some((c) => c.status === "fail")) return "fail";
  if (list.some((c) => c.status === "warn")) return "warn";
  if (list.length && list.every((c) => c.status === "ok")) return "ok";
  return "pending";
};

export function Copyable({ value, label }: { value: string; label: string }) {
  const { t } = useT();
  return (
    <div className="wizard-copy">
      <code>{value}</code>
      <Button
        size="compact"
        aria-label={label}
        onClick={() => {
          navigator.clipboard?.writeText(value).then(
            () => toast(t("org.identity.wizard.copied")),
            () => undefined,
          );
        }}
      >
        {t("org.identity.wizard.copy")}
      </Button>
    </div>
  );
}
