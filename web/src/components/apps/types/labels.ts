import type { FieldKind, RollupAggregate } from "./form";
import { t as tr } from "../../../i18n";
import type { Key } from "../../../i18n/dict";

const KINDS: ReadonlySet<string> = new Set<FieldKind>([
  "text", "textarea", "number", "boolean", "select", "multiselect",
  "date", "vault-link", "formula", "rollup", "ref",
]);
const AGGREGATES: ReadonlySet<string> = new Set<RollupAggregate>(["sum", "count", "avg", "min", "max"]);

/** Rótulo traduzido de um tipo de campo; tipo desconhecido volta como veio. */
export function fieldKindLabel(kind: string | undefined, t: typeof tr = tr): string {
  const k = kind ?? "text";
  return KINDS.has(k) ? t(`apps.fieldKind.${k}` as Key) : k;
}

/** Rótulo traduzido da agregação de um rollup; desconhecida volta como veio. */
export function rollupAggLabel(agg: string, t: typeof tr = tr): string {
  return AGGREGATES.has(agg) ? t(`apps.rollupAgg.${agg}` as Key) : agg;
}
