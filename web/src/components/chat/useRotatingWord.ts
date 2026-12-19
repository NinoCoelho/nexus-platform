// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";

/** Palavra que troca a cada `ms` (começa em ponto aleatório; para quando `active` cai). */
export function useRotatingWord(words: string[], active: boolean, ms = 2600): string {
  const key = words.join("|");
  const start = useRef(Math.floor(Math.random() * 1000));
  const [i, setI] = useState(0);
  useEffect(() => { setI(0); }, [key]);
  useEffect(() => {
    if (!active || words.length < 2) return;
    const reduce = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const id = setInterval(() => setI((n) => n + 1), ms);
    return () => clearInterval(id);
  }, [active, key, ms, words.length]);
  return words[(start.current + i) % words.length] ?? "";
}
