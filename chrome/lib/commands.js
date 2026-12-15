// Laço do page tool remoto: busca comandos do servidor (long-poll), entrega
// ao executor do painel e devolve o resultado. Um comando por vez; erros de
// rede só atrasam a próxima tentativa.

export function startCommandLoop({ client, clientId, onCommand, onState, sleep, signal }) {
  const wait = sleep || ((ms) => new Promise((r) => setTimeout(r, ms)));
  let stopped = false;
  const stop = () => { stopped = true; };
  if (signal) signal.addEventListener("abort", stop);

  const done = (async () => {
    let backoff = 1000;
    while (!stopped) {
      let batch;
      try {
        batch = await client.commands(clientId, signal);
        backoff = 1000;
        if (onState) onState("online");
      } catch (err) {
        if (stopped) break;
        if (err && err.status === 401) {
          if (onState) onState("auth");
          break; // sessão expirou: quem chamou reconecta e reinicia o laço
        }
        if (onState) onState("offline");
        await wait(backoff);
        backoff = Math.min(15000, backoff * 2);
        continue;
      }
      for (const cmd of (batch && batch.commands) || []) {
        if (stopped) break;
        if (!cmd || typeof cmd.id !== "string" || !cmd.args || typeof cmd.args !== "object") continue;
        try {
          await onCommand(cmd);
        } catch (err) {
          // O executor deveria sempre responder; se estourou, responde o erro.
          try {
            await client.sendResult(cmd.id, {
              ok: false,
              error: { code: "extension_error", message: String((err && err.message) || err) },
            });
          } catch (_) {}
        }
      }
    }
  })();
  return { stop, done };
}
