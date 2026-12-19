// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { FieldKind, RollupAggregate } from "./form";
import { t as tr } from "../../../i18n";
import type { Key } from "../../../i18n/dict";

const KINDS: ReadonlySet<string> = new Set<FieldKind>([
  "text", "textarea", "number", "boolean", "select", "multiselect",
  "date", "vault-link", "formula", "rollup", "ref",
]);
const AGGREGATES: ReadonlySet<string> = new Set<RollupAggregate>(["sum", "count", "avg", "min", "max"]);

/** Translated label of a field type; an unknown type comes back as-is. */
export function fieldKindLabel(kind: string | undefined, t: typeof tr = tr): string {
  const k = kind ?? "text";
  return KINDS.has(k) ? t(`apps.fieldKind.${k}` as Key) : k;
}

/** Translated label of a rollup aggregation; an unknown one comes back as-is. */
export function rollupAggLabel(agg: string, t: typeof tr = tr): string {
  return AGGREGATES.has(agg) ? t(`apps.rollupAgg.${agg}` as Key) : agg;
}
