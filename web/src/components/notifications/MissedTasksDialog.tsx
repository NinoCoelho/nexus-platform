import { useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import { useNotifications } from "./NotificationsProvider";

function when(start: string): string {
  const d = new Date(start);
  return Number.isNaN(d.getTime())
    ? start
    : d.toLocaleString("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Tarefas agendadas que perderam o horário: o usuário escolhe quais reexecutar. */
export function MissedTasksDialog({ onOpenSession }: { onOpenSession: (id: string) => void }) {
  const { missed } = useNotifications();
  const events = missed.missed;
  const runnable = events.filter((e) => e.assignee?.includes("agent"));
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [running, setRunning] = useState(false);

  // seleciona por padrão tudo que dá para executar, sempre que a lista mudar
  const ids = runnable.map((e) => e.id).join("|");
  useEffect(() => setSelected(new Set(ids ? ids.split("|") : [])), [ids]);

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const later = () => missed.dismiss(events.map((e) => e.id));

  const run = async () => {
    setRunning(true);
    const chosen = runnable.filter((e) => selected.has(e.id));
    const results = await Promise.allSettled(
      chosen.map((e) =>
        api<{ session_id?: string }>(
          "POST",
          `/api/vault/calendar/events/${encodeURIComponent(e.id)}/fire?path=${encodeURIComponent(e.path)}`,
        ),
      ),
    );
    const ok = chosen.filter((_, i) => results[i].status === "fulfilled");
    const failed = chosen.length - ok.length;
    if (ok.length) toast(`${ok.length} tarefa${ok.length > 1 ? "s" : ""} em execução`, "success");
    if (failed) toast(`${failed} tarefa${failed > 1 ? "s" : ""} não pôde ser executada`, "error");
    // dispensa as executadas e as não executáveis; as que falharam continuam na lista
    missed.dismiss([...ok.map((e) => e.id), ...events.filter((e) => !runnable.includes(e)).map((e) => e.id)]);
    setRunning(false);
    const first = results.find((r) => r.status === "fulfilled" && ok.length === 1);
    if (first && first.status === "fulfilled" && first.value.session_id) onOpenSession(first.value.session_id);
  };

  return (
    <Dialog
      open={events.length > 0}
      title="Tarefas perdidas"
      onClose={later}
      actions={
        <>
          <Button variant="ghost" onClick={later} disabled={running}>Mais tarde</Button>
          <Button variant="primary" onClick={() => void run()} loading={running} disabled={selected.size === 0}>
            Executar selecionadas
          </Button>
        </>
      }
    >
      <p className="nt-missed-intro">
        Estas tarefas agendadas passaram do horário enquanto o Nexus estava fora do ar. Escolha quais executar agora.
      </p>
      <ul className="nt-missed">
        {events.map((e) => {
          const canRun = runnable.includes(e);
          return (
            <li key={`${e.id}|${e.occurrence_start ?? ""}`}>
              <label className={canRun ? "" : "disabled"}>
                <input
                  type="checkbox"
                  checked={canRun && selected.has(e.id)}
                  disabled={!canRun || running}
                  onChange={() => toggle(e.id)}
                />
                <span className="nt-missed-body">
                  <span className="nt-text">{e.title}</span>
                  <span className="nt-time">
                    {when(e.start)}
                    {e.calendar_title ? ` · ${e.calendar_title}` : ""}
                    {canRun ? "" : " · não é uma tarefa do agente"}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </Dialog>
  );
}
