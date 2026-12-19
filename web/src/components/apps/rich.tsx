// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Fragment, type ReactNode } from "react";

/** Monta um texto traduzido com elementos no lugar dos placeholders. Chame `t(key, richVars(names))`
 * para obter o texto com marcadores e passe o resultado para `richParts`. */
const MARK = "\u0000";

export function richVars<K extends string>(...names: K[]): Record<K, string> {
  return Object.fromEntries(names.map((n) => [n, `${MARK}${n}${MARK}`])) as Record<K, string>;
}

export function richParts(text: string, nodes: Record<string, ReactNode>): ReactNode {
  return text.split(MARK).map((part, i) => (
    <Fragment key={i}>{i % 2 === 1 ? nodes[part] : part}</Fragment>
  ));
}
