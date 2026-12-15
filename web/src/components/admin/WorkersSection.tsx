// Workers ativos por usuário (status do supervisor) — padrão do admin:
// busca, linha clicável abre o detalhe (pid, streams, idle). Leitura pura.

import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api";
import { Button } from "../Button";
import type { UserRow, WorkerRow } from "../../types";
import { Dialog, EmptyState, Skeleton } from "../ui";

export default function WorkersSection({ users }: { users: UserRow[] }) {
  const [workers, setWorkers] = useState<WorkerRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<WorkerRow | null>(null);

  const [restarting, setRestarting] = useState(false);
  const [busyAsk, setBusyAsk] = useState(false);

  async function restart(force: boolean, target: WorkerRow | null = detail) {
    if (!target) return;
    if (detail === null) setDetail(target); // pede confirmação de "forçar" no diálogo
    setRestarting(true);
    setError("");
    try {
      await api("POST", `/admin/workers/${target.user_id}/restart${force ? "?force=true" : ""}`);
      setBusyAsk(false);
      setDetail(null);
      await refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setBusyAsk(true);
      else setError(String(e));
    } finally {
      setRestarting(false);
    }
  }

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
      } catch (e) {
        setError(String(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      workers.filter(
        (w) =>
          !term ||
          w.user_id.toLowerCase().includes(term) ||
          (emails.get(w.user_id) ?? "").toLowerCase().includes(term),
      ),
    [workers, term, emails],
  );

  return (
    <section className="wide">
      <h2>Workers</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por usuário…"
          value={search}
          aria-label="Buscar workers"
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState message={workers.length === 0 ? "nenhum worker ativo" : "nenhum worker para a busca"} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Usuário</th>
              <th>Estado</th>
              <th>PID</th>
              <th>Idle</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((w) => (
              <tr
                key={w.user_id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes do worker de ${emails.get(w.user_id) ?? w.user_id}`}
                onClick={() => setDetail(w)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(w)}
              >
                <td>{emails.get(w.user_id) ?? `${w.user_id.slice(0, 8)}…`}</td>
                <td>{w.alive ? "vivo" : "morto"}</td>
                <td className="num">{w.pid}</td>
                <td className="num">{w.idle_secs}s</td>
                <td>
                  <Button
                    disabled={restarting}
                    onClick={(e) => {
                      e.stopPropagation();
                      void restart(false, w);
                    }}
                  >
                    Reiniciar
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={detail !== null}
        title="Worker"
        onClose={() => {
          setDetail(null);
          setBusyAsk(false);
        }}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>Usuário</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>Estado</span>
              <input readOnly value={detail.alive ? `vivo (idle ${detail.idle_secs}s)` : "morto"} />
            </label>
            <label className="settings-field">
              <span>PID</span>
              <input readOnly className="num" value={detail.pid} />
            </label>
            <label className="settings-field">
              <span>Streams ativos</span>
              <input readOnly className="num" value={detail.active_streams ?? 0} />
            </label>
            <p className="settings-help">
              Reiniciar encerra este worker; o próximo uso do usuário sobe um novo, já com as
              permissões e tools atuais do grupo.
            </p>
            {busyAsk && (
              <div className="banner">
                O worker está respondendo agora. Forçar interrompe o turno em andamento.
              </div>
            )}
            <Button
              variant="primary"
              disabled={restarting}
              onClick={() => void restart(busyAsk)}
            >
              {restarting ? "Reiniciando…" : busyAsk ? "Forçar reinício" : "Reiniciar worker"}
            </Button>
            {detail.uds && (
              <label className="settings-field">
                <span>Socket UDS</span>
                <input readOnly value={detail.uds} />
              </label>
            )}
          </div>
        )}
      </Dialog>
    </section>
  );
}
