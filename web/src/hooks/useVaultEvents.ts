/** Assina o canal de eventos do vault; o handler pode ser uma arrow inline. */
import { useEffect, useRef } from "react";
import { subscribeVaultEvents, type VaultEvent } from "../components/apps/api/events";

export function useVaultEvents(handler: (event: VaultEvent) => void): void {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => subscribeVaultEvents((e) => ref.current(e)), []);
}
