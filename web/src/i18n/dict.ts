/** Dicionários por namespace. Para adicionar um namespace: criar
 * `{pt,en,es}/<ns>.json` e acrescentar as três importações abaixo.
 * `pt` é a fonte — o tipo `Key` sai das chaves dele (chave errada não compila). */
import ptChat from "./pt/chat.json";
import ptErr from "./pt/err.json";
import ptSettings from "./pt/settings.json";
import enChat from "./en/chat.json";
import enErr from "./en/err.json";
import enSettings from "./en/settings.json";
import esChat from "./es/chat.json";
import esErr from "./es/err.json";
import esSettings from "./es/settings.json";
import type { Lang } from "./config";

export type Entry = string | string[];
export type Dict = Record<string, Entry>;

const pt = { ...ptChat, ...ptErr, ...ptSettings };
const en: Dict = { ...enChat, ...enErr, ...enSettings };
const es: Dict = { ...esChat, ...esErr, ...esSettings };

export const DICTS: Record<Lang, Dict> = { pt, en, es };

/** Toda chave existente no dicionário-fonte (inclui as com sufixo de plural). */
export type Key = keyof typeof pt & string;
type PluralSuffix = "zero" | "one" | "two" | "few" | "many" | "other";
/** Chave "base": `foo_one`/`foo_other` também podem ser chamadas como `foo` com `{n}`. */
export type BaseKey = Key extends infer K
  ? K extends `${infer B}_${PluralSuffix}` ? B : K
  : never;
export type AnyKey = Key | BaseKey;
