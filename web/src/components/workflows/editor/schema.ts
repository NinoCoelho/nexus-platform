// Small JSON-Schema helpers behind SchemaForm: classify fields, coerce typed text and
// prune empty values so generated stages stay minimal. Pure; unit-tested with node.

export interface JsonSchema {
  type?: string | string[];
  title?: string;
  description?: string;
  enum?: unknown[];
  default?: unknown;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  minimum?: number;
  maximum?: number;
  format?: string;
  oneOf?: unknown[];
  anyOf?: unknown[];
  allOf?: unknown[];
  "x-widget"?: string;
  [k: string]: unknown;
}

export type Kind = "text" | "textarea" | "number" | "boolean" | "enum" | "list" | "object" | "json" | "widget";

const typeOf = (s: JsonSchema): string => {
  const t = Array.isArray(s.type) ? s.type.find((x) => x !== "null") : s.type;
  return t ?? (s.properties ? "object" : s.items ? "array" : "string");
};

export function kindOf(s: JsonSchema): Kind {
  if (s["x-widget"] && s["x-widget"] !== "textarea") return "widget";
  if (s.oneOf || s.anyOf || s.allOf) return "json"; // too dynamic for a form: raw JSON fallback
  if (Array.isArray(s.enum) && s.enum.length) return "enum";
  switch (typeOf(s)) {
    case "boolean": return "boolean";
    case "integer": case "number": return "number";
    case "array": return s.items && ["string", "number", "integer"].includes(typeOf(s.items)) && !s.items.enum ? "list" : "json";
    case "object": return s.properties && Object.keys(s.properties).length ? "object" : "json";
    default: return s["x-widget"] === "textarea" || s.format === "textarea" || (s.maxLength as number | undefined) === undefined && /prompt|goal|body|content|text|message|description/i.test(s.title ?? "") ? "textarea" : "text";
  }
}

const NUM = /^-?\d+(\.\d+)?$/;

/** Number fields may hold a `${...}` reference, so keep non-numeric text as a string. */
export function coerceNumber(text: string, integer = false): number | string | undefined {
  const t = text.trim();
  if (t === "") return undefined;
  if (NUM.test(t)) return integer ? Math.trunc(Number(t)) : Number(t);
  return text;
}

const isEmpty = (v: unknown) =>
  v === undefined || v === null || v === "" ||
  (Array.isArray(v) && v.length === 0) ||
  (typeof v === "object" && !Array.isArray(v) && Object.keys(v as object).length === 0);

/** Drop empty strings/arrays/objects (recursively) unless the schema requires the key. */
export function prune(value: unknown, schema: JsonSchema): unknown {
  if (Array.isArray(value)) return value;
  if (value && typeof value === "object") {
    const props = schema.properties ?? {};
    const req = new Set(schema.required ?? []);
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      const pv = props[k] ? prune(v, props[k]) : v;
      if (!isEmpty(pv) || req.has(k)) out[k] = pv;
    }
    return out;
  }
  return value;
}

/** Required keys with no value (template references count as a value). */
export function missingRequired(schema: JsonSchema, value: Record<string, unknown> | undefined): string[] {
  return (schema.required ?? []).filter((k) => {
    const v = value?.[k];
    return v === undefined || v === null || v === "";
  });
}

/** Initial args for an action: schema defaults only (never invent values). */
export function defaultsFor(schema: JsonSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, p] of Object.entries(schema.properties ?? {})) if (p.default !== undefined) out[k] = p.default;
  return out;
}

export const labelOf = (key: string, s: JsonSchema) => s.title ?? key.replace(/[_-]+/g, " ").replace(/^./, (c) => c.toUpperCase());

/** Stage fields for a catalog action binding: tool/mcp_tool keep their args under `args`. */
export function stageFromBinding(
  binding: { type: string; tool?: string; server?: string },
  schema: JsonSchema,
): Record<string, unknown> {
  const defaults = defaultsFor(schema);
  if (binding.type === "tool") return { type: "tool", tool: binding.tool, ...(Object.keys(defaults).length ? { args: defaults } : {}) };
  if (binding.type === "mcp_tool") {
    return { type: "mcp_tool", server: binding.server, tool: binding.tool, ...(Object.keys(defaults).length ? { args: defaults } : {}) };
  }
  return { type: binding.type, ...defaults }; // agent/gate/wait/branch/subflow: config keys sit on the stage
}
